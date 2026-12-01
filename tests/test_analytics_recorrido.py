"""El informe de analítica recorre una vez las transacciones de cada bloque."""
from datetime import datetime

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.contracts.credential import credential_id_of_tx
from blockchain.core.block import GENESIS_TIMESTAMP
from blockchain.core.transaction import (
    create_credential_transaction,
    create_issuer_register_transaction,
    create_revoke_transaction,
    create_vote_transaction,
)
from blockchain.core.wallet import Wallet
from tests.helpers import make_app


class _TransaccionesObservadas(list):
    def __init__(self, transacciones):
        super().__init__(transacciones)
        self.pasadas = 0
        self.visitas = 0

    def __iter__(self):
        self.pasadas += 1
        for transaccion in super().__iter__():
            self.visitas += 1
            yield transaccion


def _voto(billetera, altura, nonce):
    return create_vote_transaction(
        billetera.address, f"recorrido-{altura}", "A", billetera.private_key_hex, nonce=nonce,
    )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_analitica_recorre_una_vez_las_transacciones(tmp_path, monkeypatch):
    # El primer remitente empatado tendría el orden inverso si se ordena por dirección.
    autoridad, emisor = sorted(
        (Wallet.generate(), Wallet.generate()), key=lambda wallet: wallet.address, reverse=True,
    )
    estudiante = Wallet.generate()
    app = make_app(tmp_path, "recorrido", autoridad=autoridad, consensus="pow", peers=[],
                   admin_api_key="")
    nodo = app.state.node
    cadena = nodo.blockchain
    analizar = nodo.chain_analytics.analyze
    recorridos = []

    def observar(bloques, **argumentos):
        listas = [_TransaccionesObservadas(bloque["transactions"]) for bloque in bloques]
        vistas = [{**bloque, "transactions": lista} for bloque, lista in zip(bloques, listas)]
        informe = analizar(vistas, **argumentos)
        recorridos.append([(lista.pasadas, lista.visitas) for lista in listas])
        return informe

    monkeypatch.setattr(nodo.chain_analytics, "analyze", observar)
    try:
        registro = create_issuer_register_transaction(
            autoridad.address, emisor.address, "UPB", autoridad.private_key_hex, nonce=1,
        )
        emision = create_credential_transaction(
            emisor.address, estudiante.address, {
                "student_name": "Estudiante de prueba",
                "program": "IA",
                "degree": "Licenciatura",
                "issue_date": "2026-01-02",
                "credential_type": "DEGREE",
            }, emisor.private_key_hex, nonce=1,
        )
        credencial_id = credential_id_of_tx(emision.to_dict())
        revocacion = create_revoke_transaction(
            emisor.address, credencial_id, "Corrección", emisor.private_key_hex, nonce=2,
        )
        bloques = (
            (registro, _voto(estudiante, 1, 1)),
            (emision, _voto(autoridad, 2, 2)),
            (revocacion, _voto(estudiante, 3, 2)),
            (_voto(autoridad, 4, 3), _voto(emisor, 4, 3)),
        )
        inicio = GENESIS_TIMESTAMP + 86_400
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            for transacciones, intervalo in zip(bloques, (10, 30, 60, 100)):
                for transaccion in transacciones:
                    admision = await cliente.post("/transactions", json=transaccion.to_dict())
                    assert admision.status_code == 200, admision.text
                with monkeypatch.context() as reloj:
                    reloj.setattr(cadena, "_next_block_timestamp", lambda: inicio + intervalo)
                    minado = await cliente.post("/blocks/mine")
                assert minado.status_code == 200, minado.text
                assert [tx["tx_id"] for tx in minado.json()["block"]["transactions"]] == [
                    tx.tx_id for tx in transacciones
                ]

            verificacion = await cliente.get(f"/credentials/verify/{credencial_id}")
            assert verificacion.status_code == 200, verificacion.text
            assert verificacion.json()["status"] == "REVOKED"
            respuesta = await cliente.get("/ai/analytics")
            assert respuesta.status_code == 200, respuesta.text

        dia_genesis = datetime.fromtimestamp(GENESIS_TIMESTAMP).strftime("%Y-%m-%d")
        dia_bloques = datetime.fromtimestamp(inicio).strftime("%Y-%m-%d")
        informe = respuesta.json()
        assert isinstance(informe.pop("generated_at"), (int, float))
        assert informe == {
            "chain_height": 4,
            "total_transactions": 9,
            "avg_block_time_s": 30.0,
            "throughput_tps": 0.088889,
            "tx_type_distribution": {
                "VOTE": {"count": 5, "pct": 55.56},
                "GENESIS": {"count": 1, "pct": 11.11},
                "ISSUER_REGISTER": {"count": 1, "pct": 11.11},
                "CREDENTIAL_ISSUE": {"count": 1, "pct": 11.11},
                "CREDENTIAL_REVOKE": {"count": 1, "pct": 11.11},
            },
            "top_senders": [[autoridad.address, 3], [emisor.address, 3], [estudiante.address, 2]],
            "daily_tx_counts": {dia_genesis: 1, dia_bloques: 8},
            "credential_stats": {
                "issued": 1, "revoked": 1, "active": 0,
                "top_institutions": {"UPB": 1}, "top_programs": {"IA": 1},
                "local_verifications": 1,
            },
            "network_health_score": 0.8,
            "recommendations": ["Red operando dentro de parámetros óptimos"],
        }
        assert list(informe["tx_type_distribution"]) == [
            "VOTE", "GENESIS", "ISSUER_REGISTER", "CREDENTIAL_ISSUE", "CREDENTIAL_REVOKE",
        ]
        assert recorridos == [[(1, 1), (1, 2), (1, 2), (1, 2), (1, 2)]]
    finally:
        cadena.close()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_analitica_mide_el_orden_canonico_sin_copiar_la_lista_de_vistas(tmp_path, monkeypatch):
    app = make_app(tmp_path, "intervalos", consensus="pow", peers=[], admin_api_key="")
    otra_app = make_app(tmp_path, "rama", consensus="pow", peers=[], admin_api_key="")
    nodo = app.state.node
    cadena = nodo.blockchain
    otra_cadena = otra_app.state.node.blockchain
    analizar = nodo.chain_analytics.analyze
    cortes_por_consulta = []
    inicio = GENESIS_TIMESTAMP + 86_400
    votante, otro_votante = Wallet.generate(), Wallet.generate()

    class VistasObservadas(list):
        def __init__(self, bloques):
            super().__init__(bloques)
            self.cortes = []

        def __getitem__(self, indice):
            if isinstance(indice, slice):
                self.cortes.append(indice)
            return super().__getitem__(indice)

    def observar(bloques, **argumentos):
        vistas = VistasObservadas(bloques)
        informe = analizar(vistas, **argumentos)
        cortes_por_consulta.append(vistas.cortes)
        return informe

    async def minar(cliente, destino, billetera, altura, intervalo):
        voto = _voto(billetera, altura, altura)
        admision = await cliente.post("/transactions", json=voto.to_dict())
        assert admision.status_code == 200, admision.text
        with monkeypatch.context() as reloj:
            reloj.setattr(destino, "_next_block_timestamp", lambda: inicio + intervalo)
            minado = await cliente.post("/blocks/mine")
        assert minado.status_code == 200, minado.text
        bloque = minado.json()["block"]
        assert bloque["header"]["timestamp"] == inicio + intervalo
        assert [tx["tx_id"] for tx in bloque["transactions"]] == [voto.tx_id]

    async def comprobar(cliente, altura, promedio, tps, billetera=None):
        respuesta = await cliente.get("/ai/analytics")
        assert respuesta.status_code == 200, respuesta.text
        informe = respuesta.json()
        assert informe["chain_height"] == altura
        assert informe["total_transactions"] == altura + 1
        assert informe["avg_block_time_s"] == promedio
        assert informe["throughput_tps"] == tps
        assert informe["tx_type_distribution"]["GENESIS"]["count"] == 1
        assert informe["top_senders"] == ([[billetera.address, altura]] if billetera else [])

    monkeypatch.setattr(nodo.chain_analytics, "analyze", observar)
    try:
        async with (
            AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente,
            AsyncClient(transport=ASGITransport(app=otra_app), base_url="http://127.0.0.1") as otro,
        ):
            await comprobar(cliente, 0, 0.0, 0.0)
            await minar(cliente, cadena, votante, 1, 1)
            await comprobar(cliente, 1, 0.0, 0.0, votante)
            await minar(cliente, cadena, votante, 2, 5)
            await comprobar(cliente, 2, 4.0, 0.5, votante)
            # El tercer timestamp retrocede sin violar la mediana de consenso.
            await minar(cliente, cadena, votante, 3, 4)
            await comprobar(cliente, 3, 1.5, 1.0, votante)

            for altura, intervalo in enumerate((2, 4, 7, 12), start=1):
                await minar(otro, otra_cadena, otro_votante, altura, intervalo)
            reemplazo, motivo = cadena.replace_chain([bloque.to_dict() for bloque in otra_cadena.chain])
            assert reemplazo, motivo
            await comprobar(cliente, 4, 3.333, 0.4, otro_votante)

        assert cortes_por_consulta == [[], [], [], [], []]
    finally:
        cadena.close()
        otra_cadena.close()
