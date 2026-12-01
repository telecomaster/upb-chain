"""Regresiones HTTP del verificador con el cuerpo completo de la credencial."""
import asyncio
from threading import Event

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_candidate
from tests.test_credencial_publica_concurrencia import _CandadoObservado
from tests.test_credentials_chain import _datos, _emitir, _minar_api, _registrar, _revocar


pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def emision_pendiente(tmp_path):
    app = make_app(tmp_path, autoridad=Wallet.generate(), web_profile="academica", peers=[])
    nodo = app.state.node
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            emisor = Wallet.generate()
            await _registrar(cliente, emisor)
            assert await _minar_api(cliente) == 1
            emision = await _emitir(cliente, emisor, Wallet.generate())
            assert emision.status_code == 200, emision.text
            yield cliente, nodo, emisor, emision.json()
    finally:
        nodo.blockchain.close()


async def test_verificacion_interna_no_bloquea_salud(emision_pendiente, monkeypatch):
    cliente, nodo, _, emision = emision_pendiente
    ruta = f"/credentials/verify/{emision['credential_id']}"
    referencia = await cliente.get(ruta)
    assert referencia.status_code == 200
    assert referencia.json()["status"] == "PENDING"

    cadena = nodo.blockchain
    candado = cadena._lock
    bucle = asyncio.get_running_loop()
    tomado = asyncio.Event()
    lector = asyncio.Event()
    soltar = Event()
    liberado = Event()

    def retener():
        with candado:
            bucle.call_soon_threadsafe(tomado.set)
            soltar.wait(3)
            liberado.set()

    observado = _CandadoObservado(candado, lambda: bucle.call_soon_threadsafe(lector.set))
    with monkeypatch.context() as parche:
        parche.setattr(cadena, "_lock", observado)
        retencion = bucle.run_in_executor(None, retener)
        lectura = None
        try:
            await asyncio.wait_for(tomado.wait(), 5)
            lectura = asyncio.create_task(cliente.get(ruta))
            await asyncio.wait_for(lector.wait(), 5)
            salud = await asyncio.wait_for(cliente.get("/health"), 5)
            assert salud.status_code == 200 and salud.json()["height"] == 1
            assert not liberado.is_set(), "/health esperó el candado de la cadena"
        finally:
            soltar.set()
            await retencion
            if lectura is not None:
                respuesta = await asyncio.wait_for(lectura, 5)

    assert respuesta.status_code == 200
    assert respuesta.content == referencia.content


async def test_verificacion_interna_lee_emision_coherente(emision_pendiente, monkeypatch):
    cliente, nodo, _, emision = emision_pendiente
    cadena = nodo.blockchain
    ruta = f"/credentials/verify/{emision['credential_id']}"
    contador = nodo.counters.get("verificaciones_locales")
    previo = await cliente.get(ruta)
    bloque = mine_candidate(cadena)
    escritura_terminada = Event()

    def esperar_escritura():
        assert escritura_terminada.wait(5), "La confirmación del bloque no terminó"

    observado = _CandadoObservado(cadena._lock, esperar_escritura)

    def aplicar_bloque():
        try:
            assert observado.ingreso.wait(5), "El verificador no intentó leer la cadena"
            return cadena.add_block(bloque)
        finally:
            escritura_terminada.set()

    with monkeypatch.context() as parche:
        parche.setattr(cadena, "_lock", observado)
        escritura = asyncio.get_running_loop().run_in_executor(None, aplicar_bloque)
        try:
            intercalado = await cliente.get(ruta)
        finally:
            assert await asyncio.wait_for(escritura, 6) == (True, "OK")
    posterior = await cliente.get(ruta)

    assert [r.status_code for r in (previo, intercalado, posterior)] == [200, 200, 200]
    antes, durante, despues = (r.json() for r in (previo, intercalado, posterior))
    assert antes["status"] == "PENDING" and antes["confirmations"] == 0
    assert despues["status"] == "CONFIRMED" and despues["confirmations"] == 1
    assert despues["block_index"] == 2
    assert antes["tx_id"] == despues["tx_id"] == emision["tx_id"]
    assert durante in (antes, despues), f"Estado intercalado imposible: {durante}"
    assert nodo.counters.get("verificaciones_locales") - contador == 3


async def test_verificacion_interna_preserva_cuerpos_y_conteo(emision_pendiente):
    cliente, nodo, emisor, emision = emision_pendiente
    ident, tx_id = emision["credential_id"], emision["tx_id"]
    contador = nodo.counters.get("verificaciones_locales")
    campos = {"valid", "status", "verdict", "reason", "credential", "block_index", "confirmations"}

    async def consultar(cid, estado, veredicto, motivo, tx, bloque=None, confirmaciones=0,
                       revocacion_pendiente=False):
        completa = await cliente.get(f"/credentials/verify/{cid}")
        publica = await cliente.get(f"/public/credentials/verify/{cid}")
        assert completa.status_code == publica.status_code == 200
        cuerpo = completa.json()
        claves = campos.copy()
        if tx is not None:
            claves.add("tx_id")
        if estado == "CONFIRMED":
            claves.add("pending_revocation")
        assert set(cuerpo) == claves
        assert cuerpo["status"] == estado and cuerpo["valid"] is (estado == "CONFIRMED")
        assert cuerpo["verdict"] == veredicto and cuerpo["reason"] == motivo
        assert cuerpo.get("tx_id") == tx
        assert cuerpo["block_index"] == bloque and cuerpo["confirmations"] == confirmaciones
        if bloque is None:
            assert cuerpo["credential"] is None
        else:
            assert cuerpo["credential"]["credential_id"] == cid
            assert cuerpo["credential"]["block_number"] == bloque
            assert cuerpo["credential"]["issuer_address"] == emisor.address
        assert cuerpo.get("pending_revocation", False) is revocacion_pendiente
        assert publica.json() == {
            "status": estado, "valid": estado == "CONFIRMED", "tx_id": tx,
            "pending_revocation": revocacion_pendiente,
        }
        return cuerpo

    await consultar(ident, "PENDING", "PENDIENTE", "Emitida, pendiente de minado (en el mempool)", tx_id)
    assert await _minar_api(cliente) == 2
    await consultar(ident, "CONFIRMED", "VÁLIDA", "Credencial válida y activa", tx_id, 2, 1)

    motivo = "Corrección de prueba"
    revocacion = await _revocar(cliente, emisor, ident, motivo)
    assert revocacion.status_code == 200
    await consultar(ident, "CONFIRMED", "VÁLIDA", "Credencial válida y activa", tx_id, 2, 1,
                    revocacion_pendiente=True)
    vencida = await _emitir(cliente, emisor, Wallet.generate(), _datos(expiry_date="2001-01-01"))
    assert vencida.status_code == 200, vencida.text
    assert await _minar_api(cliente) == 3

    revocada = await consultar(ident, "REVOKED", "REVOCADA", f"Revocada: {motivo}", tx_id, 2, 2)
    assert revocada["credential"]["revocation_block"] == 3
    assert revocada["credential"]["revocation_tx"] == revocacion.json()["tx_id"]
    vencida = vencida.json()
    await consultar(vencida["credential_id"], "EXPIRED", "EXPIRADA", "Credencial expirada",
                    vencida["tx_id"], 3, 1)
    await consultar("0" * 32, "NOT_FOUND", "NO ENCONTRADA", "Credencial no encontrada", None)
    assert nodo.counters.get("verificaciones_locales") - contador == 12
