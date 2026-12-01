"""Regresiones HTTP del listado de credenciales durante un cambio de altura."""
import asyncio
from threading import Event

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from blockchain.contracts.credential import CredentialState
from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_candidate
from tests.test_credentials_chain import _emitir, _minar_api, _registrar, _revocar

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def listado(tmp_path):
    app = make_app(tmp_path, autoridad=Wallet.generate(), consensus="pow", peers=[])
    cadena = app.state.node.blockchain
    emisor = Wallet.generate()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as cliente:
            await _registrar(cliente, emisor)
            emitidas = []
            for _ in range(2):
                emision = await _emitir(cliente, emisor, Wallet.generate())
                assert emision.status_code == 200, emision.text
                emitidas.append(emision.json())
            assert await _minar_api(cliente) == 1
            segunda = emitidas[1]["credential_id"]
            revocacion = await _revocar(cliente, emisor, segunda, "Corrección de prueba")
            assert revocacion.status_code == 200, revocacion.text
            yield cliente, cadena, f"/credentials/issuer/{emisor.address}", emitidas, revocacion.json()
    finally:
        cadena.close()


async def test_listado_emisor_coherente_durante_confirmacion(listado, monkeypatch):
    cliente, cadena, ruta, emitidas, revocacion = listado
    previa = await cliente.get(ruta)
    bloque = mine_candidate(cadena)
    primera_fila = Event()
    bloque_aplicado = Event()
    resumen = CredentialState.credential_summary

    def resumir(estado, credential_id, altura, *args, **kwargs):
        resultado = resumen(estado, credential_id, altura, *args, **kwargs)
        if credential_id == emitidas[0]["credential_id"]:
            primera_fila.set()
            assert bloque_aplicado.wait(5), "La primera fila impidió confirmar el bloque"
        return resultado

    def confirmar():
        try:
            assert primera_fila.wait(5), "El listado no empezó a resumir sus filas"
            return cadena.add_block(bloque)
        finally:
            bloque_aplicado.set()

    with monkeypatch.context() as observador:
        observador.setattr(CredentialState, "credential_summary", resumir)
        escritura = asyncio.get_running_loop().run_in_executor(None, confirmar)
        try:
            intercalada = await cliente.get(ruta)
        finally:
            primera_fila.set()
            assert await asyncio.wait_for(escritura, 6) == (True, "OK")
    posterior = await cliente.get(ruta)

    assert [r.status_code for r in (previa, intercalada, posterior)] == [200, 200, 200]
    antes, durante, despues = (r.json() for r in (previa, intercalada, posterior))
    for cuerpo in (antes, despues):
        filas = cuerpo["credentials"]
        assert cuerpo == {"issuer_address": ruta.rsplit("/", 1)[1], "count": 2, "credentials": filas}
        assert [(f["credential_id"], f["tx_id"]) for f in filas] == [
            (e["credential_id"], e["tx_id"]) for e in emitidas
        ]
        assert [f["block_index"] for f in filas] == [1, 1]
        assert all({"student_name", "grade", "metadata"}.isdisjoint(fila) for fila in filas)
    assert [(f["confirmations"], f["status"], f["pending_revocation"]) for f in antes["credentials"]] == [
        (1, "CONFIRMED", False), (1, "CONFIRMED", True),
    ]
    assert [(f["confirmations"], f["status"], f["pending_revocation"]) for f in despues["credentials"]] == [
        (2, "CONFIRMED", False), (2, "REVOKED", False),
    ]
    assert despues["credentials"][1]["revocation_tx"] == revocacion["tx_id"]
    assert despues["credentials"][1]["revocation_block"] == bloque.header.index
    assert durante in (antes, despues), "El listado mezcló alturas o estados de revocación"


async def test_listado_emisor_no_bloquea_salud(listado, monkeypatch):
    cliente, cadena, _, _, _ = listado
    ruta = "/credentials/issuer/nadie"
    candado = cadena._lock
    bucle = asyncio.get_running_loop()
    tomado = asyncio.Event()
    intento = asyncio.Event()
    soltar = Event()
    salida_del_guardia = Event()

    class CandadoObservado:
        def __enter__(self):
            bucle.call_soon_threadsafe(intento.set)
            return candado.__enter__()

        def __exit__(self, *exc_info):
            return candado.__exit__(*exc_info)

    def retener():
        with candado:
            bucle.call_soon_threadsafe(tomado.set)
            soltar.wait(3)
            salida_del_guardia.set()

    with monkeypatch.context() as observador:
        observador.setattr(cadena, "_lock", CandadoObservado())
        guardia = bucle.run_in_executor(None, retener)
        consulta = None
        try:
            await asyncio.wait_for(tomado.wait(), 5)
            consulta = asyncio.create_task(cliente.get(ruta))
            await asyncio.wait_for(intento.wait(), 5)
            salud = await cliente.get("/health")
            assert salud.status_code == 200
            assert salud.json()["height"] == 1
            assert not salida_del_guardia.is_set(), "/health esperó el candado del listado"
        finally:
            soltar.set()
            await guardia
            if consulta is not None:
                respuesta = await asyncio.wait_for(consulta, 5)

    assert respuesta.status_code == 200
    assert respuesta.json() == {"issuer_address": "nadie", "count": 0, "credentials": []}
