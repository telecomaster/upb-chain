"""El informe de analítica agrupa las transacciones por fecha local."""
import sys
from collections import Counter
from datetime import date, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.block import GENESIS_TIMESTAMP
from blockchain.core.transaction import create_vote_transaction
from blockchain.core.wallet import Wallet
from tests.helpers import make_app


@pytest.mark.integration
@pytest.mark.asyncio
async def test_analitica_formatea_una_vez_cada_dia_local(tmp_path, monkeypatch):
    app = make_app(tmp_path, "conteos-diarios", consensus="pow", peers=[], admin_api_key="")
    nodo = app.state.node
    cadena = nodo.blockchain
    votante = Wallet.generate()
    genesis = datetime.fromtimestamp(GENESIS_TIMESTAMP)
    medianoche = datetime.combine(genesis.date() + timedelta(days=14), datetime.min.time())
    marcas = [
        (medianoche + timedelta(seconds=intervalo)).timestamp()
        for intervalo in (-43_200, -30, 30, -15)
    ]
    conteos_diarios = nodo.chain_analytics._daily_counts
    formatos = Counter()

    def registrar_formato(_marco, evento, funcion):
        if evento == "c_call" and funcion.__name__ == "strftime":
            fecha = funcion.__self__
            if isinstance(fecha, date):
                formatos[fecha.date() if isinstance(fecha, datetime) else fecha] += 1

    def observar_conteos(bloques):
        perfil_previo = sys.getprofile()
        sys.setprofile(registrar_formato)
        try:
            return conteos_diarios(bloques)
        finally:
            sys.setprofile(perfil_previo)

    monkeypatch.setattr(nodo.chain_analytics, "_daily_counts", observar_conteos)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            for altura, marca in enumerate(marcas, start=1):
                voto = create_vote_transaction(
                    votante.address, f"conteos-diarios-{altura}", "A", votante.private_key_hex, nonce=altura,
                )
                admision = await cliente.post("/transactions", json=voto.to_dict())
                assert admision.status_code == 200, admision.text
                # El último bloque vuelve al día anterior y respeta la mediana de consenso.
                with monkeypatch.context() as reloj:
                    reloj.setattr(cadena, "_next_block_timestamp", lambda: marca)
                    minado = await cliente.post("/blocks/mine")
                assert minado.status_code == 200, minado.text
                assert minado.json()["block"]["header"]["timestamp"] == marca

            informe = await cliente.get("/ai/analytics")
            assert informe.status_code == 200, informe.text

        fechas = [genesis.date(), datetime.fromtimestamp(marcas[0]).date(), medianoche.date()]
        esperado = [(fecha.strftime("%Y-%m-%d"), total) for fecha, total in zip(fechas, (1, 3, 1))]
        assert list(informe.json()["daily_tx_counts"].items()) == esperado
        assert formatos == Counter(fechas)
    finally:
        cadena.close()
