"""Regresiones HTTP de concurrencia del verificador público."""
import asyncio
from threading import Event

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_candidate
from tests.test_credentials_chain import _emitir, _minar_api, _registrar, _revocar


pytestmark = pytest.mark.integration


class _CandadoObservado:
    """Avisa al test antes de que el primer lector adquiera el candado real."""

    def __init__(self, candado, al_primer_ingreso):
        self.candado = candado
        self.al_primer_ingreso = al_primer_ingreso
        self.ingreso = Event()

    def __enter__(self):
        if not self.ingreso.is_set():
            self.ingreso.set()
            self.al_primer_ingreso()
        return self.candado.__enter__()

    def __exit__(self, *exc_info):
        return self.candado.__exit__(*exc_info)


@pytest_asyncio.fixture
async def credencial_con_revocacion_pendiente(tmp_path):
    app = make_app(tmp_path, autoridad=Wallet.generate(), web_profile="academica")
    nodo = app.state.node
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            emisor = Wallet.generate()
            await _registrar(cliente, emisor)
            emision = await _emitir(cliente, emisor, Wallet.generate())
            assert emision.status_code == 200
            await _minar_api(cliente)
            ident = emision.json()["credential_id"]
            revocacion = await _revocar(cliente, emisor, ident, "Corrección de prueba")
            assert revocacion.status_code == 200
            ruta = f"/public/credentials/verify/{ident}"
            yield cliente, nodo, ruta, emision.json()["tx_id"]
    finally:
        nodo.blockchain.close()


@pytest.mark.parametrize("html", [False, True], ids=["json", "html"])
async def test_verificador_publico_no_bloquea_salud(credencial_con_revocacion_pendiente, monkeypatch, html):
    cliente, nodo, ruta, _ = credencial_con_revocacion_pendiente
    if html:
        ruta = "/verify/" + ruta.rsplit("/", 1)[1]
    referencia = await cliente.get(ruta)
    assert referencia.status_code == 200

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
    with monkeypatch.context() as m:
        m.setattr(cadena, "_lock", observado)
        retencion = bucle.run_in_executor(None, retener)
        lectura = None
        try:
            await asyncio.wait_for(tomado.wait(), 5)
            lectura = asyncio.create_task(cliente.get(ruta))
            await asyncio.wait_for(lector.wait(), 5)
            assert (await cliente.get("/health")).status_code == 200
            assert not liberado.is_set(), "/health esperó el candado de la cadena"
        finally:
            soltar.set()
            await retencion
            if lectura is not None:
                respuesta = await asyncio.wait_for(lectura, 5)

    assert respuesta.status_code == 200
    assert respuesta.content == referencia.content


@pytest.mark.parametrize("html", [False, True], ids=["json", "html"])
async def test_verificador_publico_lee_revocacion_coherente(credencial_con_revocacion_pendiente, monkeypatch, html):
    cliente, nodo, ruta, tx_emision = credencial_con_revocacion_pendiente
    if html:
        ruta = "/verify/" + ruta.rsplit("/", 1)[1]
    cadena = nodo.blockchain
    inicio_contador = nodo.counters.get("verificaciones_locales")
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

    with monkeypatch.context() as m:
        m.setattr(cadena, "_lock", observado)
        escritura = asyncio.get_running_loop().run_in_executor(None, aplicar_bloque)
        try:
            intercalado = await cliente.get(ruta)
        finally:
            assert await asyncio.wait_for(escritura, 6) == (True, "OK")
    posterior = await cliente.get(ruta)

    assert [r.status_code for r in (previo, intercalado, posterior)] == [200, 200, 200]
    assert nodo.counters.get("verificaciones_locales") - inicio_contador == 3
    if html:
        assert "Revocación pendiente" in previo.text
        assert "REVOCADA" in posterior.text
        assert intercalado.content in (previo.content, posterior.content)
        return
    antes, durante, despues = (r.json() for r in (previo, intercalado, posterior))
    assert antes == {"status": "CONFIRMED", "valid": True, "pending_revocation": True, "tx_id": tx_emision}
    assert despues == {"status": "REVOKED", "valid": False, "pending_revocation": False, "tx_id": tx_emision}
    assert durante in (antes, despues), f"Estado intercalado imposible: {durante}"
