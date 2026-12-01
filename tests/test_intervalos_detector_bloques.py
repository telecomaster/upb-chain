"""La lectura del bloque calcula una sola vez las estadísticas de sus intervalos."""
from collections import Counter
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from ai.anomaly import detector as modulo_detector
from ai.anomaly.detector import BlockAnomalyDetector
from blockchain.core.block import GENESIS_TIMESTAMP
from blockchain.core.transaction import Transaction, TransactionType
from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_candidate


def _historial(nodo):
    detector = nodo.block_anomaly_detector
    return tuple(detector._block_times), tuple(detector._block_sizes), tuple(nodo._bloques_vistos)


def _regla_intervalo(informe):
    return next(regla for regla in informe["explicacion"]
                if regla["caracteristica"] == "desvio_intervalo")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_detalle_del_bloque_comparte_reducciones_sin_registrar_lecturas(tmp_path, monkeypatch):
    app = make_app(tmp_path, "intervalos", consensus="pow", peers=[])
    nodo = app.state.node
    cadena = nodo.blockchain
    billetera = Wallet.generate()
    numpy = modulo_detector.np
    llamadas = Counter()

    def contar(nombre):
        reducir = getattr(numpy, nombre)

        def observar(intervalos):
            llamadas[nombre] += 1
            return reducir(intervalos)

        return observar

    np_observado = SimpleNamespace(mean=contar("mean"), std=contar("std"))
    reducciones = []
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as cliente:
            for altura, desplazamiento in enumerate((10, 30, 60, 100), 1):
                sello = GENESIS_TIMESTAMP + desplazamiento
                voto = Transaction(
                    type=TransactionType.VOTE,
                    sender=billetera.address,
                    recipient="VOTING_CONTRACT",
                    payload={"election_id": f"intervalos-{altura}", "choice": "A"},
                    timestamp=sello,
                    nonce=altura,
                )
                voto.sign(billetera.private_key_hex)
                with monkeypatch.context() as parche:
                    parche.setattr(cadena, "_next_block_timestamp", lambda: sello)
                    bloque = mine_candidate(cadena, [voto])
                ok, motivo = cadena.add_block(bloque)
                assert ok, motivo
                nodo.announce_block(bloque.to_dict())

                antes = _historial(nodo)
                informes = []
                with monkeypatch.context() as parche:
                    parche.setattr(modulo_detector, "np", np_observado)
                    for _ in range(2):
                        llamadas.clear()
                        respuesta = await cliente.get(f"/blocks/{altura}")
                        assert respuesta.status_code == 200, respuesta.text
                        cuerpo = respuesta.json()
                        informe = cuerpo.pop("anomaly")
                        assert cuerpo == bloque.to_dict()
                        assert isinstance(informe.pop("timestamp"), (int, float))
                        informes.append(informe)
                        reducciones.append((llamadas["mean"], llamadas["std"]))
                assert _historial(nodo) == antes
                assert informes[0] == informes[1]
                assert informes[0]["score"] == 0.0
                assert informes[0]["is_anomaly"] is False
                assert informes[0]["features"] == {
                    "n_transactions": 1, "difficulty": bloque.header.difficulty, "timestamp": sello,
                }

                if altura == 1:
                    assert (_regla_intervalo(informes[0])["valor"],
                            _regla_intervalo(informes[0])["referencia"]) == (0.0, 0.0)
                if altura == 2:
                    assert _regla_intervalo(informes[0]) == {
                        "caracteristica": "desvio_intervalo", "valor": 10.0, "referencia": 30.0,
                        "contribucion": 0.0, "regla": "|intervalo - media| > 3·desv",
                    }
    finally:
        cadena.close()
    assert reducciones == [(0, 0)] * 2 + [(1, 1)] * 6


@pytest.mark.parametrize(
    ("historico", "sello", "n_txs", "desvio", "umbral", "puntos", "score"),
    [
        (range(100, 200, 10), 210, 0, 9.0, 9.0, 0.0, 0.2),
        (range(100, 210, 10), 220, 201, 9.0909, 8.6244, 0.5, 0.8),
    ],
    ids=["igual-a-tres-desviaciones", "por-encima"],
)
def test_regla_de_intervalo_solo_puntua_al_superar_el_umbral(
    historico, sello, n_txs, desvio, umbral, puntos, score,
):
    detector = BlockAnomalyDetector()
    for timestamp in historico:
        detector.record_block({"header": {"timestamp": timestamp}, "transactions": [{}]})

    informe = detector.record_block({
        "header": {"timestamp": sello, "difficulty": 1},
        "transactions": [{}] * n_txs,
    }).to_dict()
    regla = _regla_intervalo(informe)
    assert (regla["valor"], regla["referencia"], regla["contribucion"]) == (desvio, umbral, puntos)
    assert informe["score"] == score == sum(regla["contribucion"] for regla in informe["explicacion"])
    assert informe["is_anomaly"] is (puntos > 0.0)
    assert any("Intervalo de bloque anómalo" in motivo for motivo in informe["explanation"]) is (puntos > 0.0)
