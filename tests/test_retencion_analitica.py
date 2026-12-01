"""La analítica libera el informe y las vistas de la cadena al responder."""
from weakref import ref

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.transaction import Transaction, TransactionType
from blockchain.core.wallet import Wallet
from tests.helpers import make_app


class _VistaBloque(dict):
    """La vista materializada permite observar cuánto tiempo se conserva."""


async def _minar_voto(cliente):
    billetera = Wallet.generate()
    voto = Transaction(
        type=TransactionType.VOTE,
        sender=billetera.address,
        recipient="VOTACION",
        payload={"election_id": "retencion-analitica", "choice": "A"},
        nonce=1,
    )
    voto.sign(billetera.private_key_hex)
    admision = await cliente.post("/transactions", json=voto.to_dict())
    assert admision.status_code == 200, admision.text
    minado = await cliente.post("/blocks/mine")
    assert minado.status_code == 200, minado.text
    assert [tx["tx_id"] for tx in minado.json()["block"]["transactions"]] == [voto.tx_id]
    return billetera.address


@pytest.mark.integration
@pytest.mark.asyncio
async def test_analitica_libera_sus_vistas_y_refleja_la_rama_canonica(tmp_path, monkeypatch):
    app = make_app(tmp_path, "analitica", consensus="pow", peers=[], admin_api_key="")
    fuente = make_app(tmp_path, "fuente", consensus="pow", peers=[], admin_api_key="")
    cadena = app.state.node.blockchain
    cadena_fuente = fuente.state.node.blockchain
    analitica = app.state.node.chain_analytics
    analizar = analitica.analyze
    observaciones = []

    def observar(bloques, **kwargs):
        bloques[:] = [_VistaBloque(bloque) for bloque in bloques]
        informe = analizar(bloques, **kwargs)
        observaciones.append((tuple(ref(bloque) for bloque in bloques), ref(informe)))
        return informe

    def objetos_vivos(observacion):
        vistas, informe = observacion
        return sum(vista() is not None for vista in vistas), informe() is not None

    monkeypatch.setattr(analitica, "analyze", observar)
    try:
        async with (
            AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as cliente,
            AsyncClient(transport=ASGITransport(app=fuente), base_url="http://localhost") as otro,
        ):
            remitente_anterior = await _minar_voto(cliente)
            anterior = await cliente.get("/ai/analytics")
            assert anterior.status_code == 200, anterior.text
            assert anterior.json()["chain_height"] == 1
            assert anterior.json()["total_transactions"] == 2
            assert anterior.json()["top_senders"] == [[remitente_anterior, 1]]
            retenidos_al_responder = objetos_vivos(observaciones[0])

            remitente_nuevo = await _minar_voto(otro)
            remitente_extension = await _minar_voto(otro)
            ok, motivo = cadena.replace_chain([bloque.to_dict() for bloque in cadena_fuente.chain])
            assert ok, motivo
            retenidos_tras_reorganizar = objetos_vivos(observaciones[0])

            actual = await cliente.get("/ai/analytics")
            assert actual.status_code == 200, actual.text
            datos = actual.json()
            assert datos["chain_height"] == 2
            assert datos["total_transactions"] == 3
            assert datos["top_senders"] == [[remitente_nuevo, 1], [remitente_extension, 1]]
            assert datos["tx_type_distribution"] == {
                "VOTE": {"count": 2, "pct": 66.67},
                "GENESIS": {"count": 1, "pct": 33.33},
            }
            assert datos["credential_stats"] == anterior.json()["credential_stats"]
            assert [len(vistas) for vistas, _ in observaciones] == [2, 3]
            assert (
                retenidos_al_responder,
                retenidos_tras_reorganizar,
                objetos_vivos(observaciones[1]),
            ) == ((0, False), (0, False), (0, False))
    finally:
        cadena.close()
        cadena_fuente.close()
