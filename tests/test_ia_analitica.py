"""/ai/analytics: institución desde el registro de emisores y verificaciones locales (sin métrica fantasma)."""
import asyncio
import os
import threading
import time

os.environ.setdefault("NODE_PORT", "0")

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.wallet import Wallet
from tests.helpers import make_app


@pytest.mark.asyncio
async def test_analitica_institucion_y_verificaciones_locales(tmp_path):
    autoridad = Wallet.generate()
    app = make_app(tmp_path, autoridad=autoridad, mining_difficulty=1)
    emisor, estudiante = Wallet.generate(), Wallet.generate()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        r = await c.post("/credentials/issuers",
                         json={"issuer_address": emisor.address, "institution_code": "UPB"})
        assert r.status_code == 200, r.text
        assert (await c.post("/blocks/mine", json={})).status_code == 200
        r = await c.post("/credentials/issue", json={
            "issuer_address": emisor.address, "student_address": estudiante.address,
            "private_key_hex": emisor.private_key_hex,
            "credential_data": {"student_name": "Ana", "program": "IA", "degree": f"Lic {time.time_ns()}",
                                "issue_date": "2026-06-10", "credential_type": "DEGREE", "grade": 90}})
        assert r.status_code == 200, r.text
        cid = r.json()["credential_id"]
        assert (await c.post("/blocks/mine", json={})).status_code == 200

        antes = (await c.get("/ai/analytics")).json()["credential_stats"]
        assert antes["top_institutions"] == {"UPB": 1}
        assert "verified" not in antes and antes["local_verifications"] == 0

        await c.get(f"/credentials/verify/{cid}")
        await c.get(f"/verify/{cid}")
        rep = (await c.get("/ai/analytics")).json()
        assert rep["credential_stats"]["local_verifications"] == 2
        assert not any("verificaciones registradas" in x for x in rep["recommendations"])


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelar_primera", [False, True], ids=["respuesta", "cancelacion"])
async def test_analitica_acota_concurrencia_por_nodo(tmp_path, monkeypatch, cancelar_primera):
    app = make_app(tmp_path, nombre="analitica")
    otro_nodo = make_app(tmp_path, nombre="otro")
    analitica = app.state.node.chain_analytics
    analizar = analitica.analyze
    loop = asyncio.get_running_loop()
    hilo_api = threading.get_ident()
    iniciado = asyncio.Event()
    calculado = asyncio.Event()
    primera_llamada = threading.Event()
    continuar = threading.Event()

    def analizar_con_pausa(*args, **kwargs):
        if primera_llamada.is_set():
            return analizar(*args, **kwargs)
        primera_llamada.set()
        loop.call_soon_threadsafe(iniciado.set)
        try:
            assert threading.get_ident() != hilo_api, "El informe bloquea el ciclo de la API"
            assert continuar.wait(timeout=15), "No se liberó el análisis de prueba"
            return analizar(*args, **kwargs)
        finally:
            loop.call_soon_threadsafe(calculado.set)

    monkeypatch.setattr(analitica, "analyze", analizar_con_pausa)
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente,
        AsyncClient(transport=ASGITransport(app=otro_nodo), base_url="http://127.0.0.1") as otro,
    ):
        informe = asyncio.create_task(cliente.get("/ai/analytics"))
        try:
            await asyncio.wait_for(iniciado.wait(), timeout=5)
            if informe.done():
                await informe

            salud = await asyncio.wait_for(cliente.get("/health"), timeout=5)
            assert salud.status_code == 200
            if cancelar_primera:
                informe.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(informe, timeout=5)

            ocupado = await asyncio.wait_for(cliente.get("/ai/analytics"), timeout=5)
            assert ocupado.status_code == 503
            assert int(ocupado.headers["Retry-After"]) > 0
            respuesta_otro_nodo = await asyncio.wait_for(otro.get("/ai/analytics"), timeout=5)
            assert respuesta_otro_nodo.status_code == 200

            continuar.set()
            if not cancelar_primera:
                respuesta = await asyncio.wait_for(informe, timeout=5)
                assert respuesta.status_code == 200
                assert respuesta.json()["chain_height"] == 0
                libre = await asyncio.wait_for(cliente.get("/ai/analytics"), timeout=5)
                assert libre.status_code == 200
        finally:
            continuar.set()
            await asyncio.gather(informe, return_exceptions=True)
            if primera_llamada.is_set():
                await asyncio.wait_for(calculado.wait(), timeout=5)
