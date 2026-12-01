"""Regresiones HTTP del código QR de una credencial."""
import asyncio
from io import BytesIO
from threading import Event

import pytest
import pytest_asyncio
import qrcode
from httpx import ASGITransport, AsyncClient

from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_candidate
from tests.test_credencial_publica_concurrencia import _CandadoObservado
from tests.test_credentials_chain import _minar_api
from tests.test_qr_verify import _emitida


pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def qr_pendiente(tmp_path, request):
    opciones = getattr(request, "param", {})
    app = make_app(tmp_path, autoridad=Wallet.generate(), peers=[], **opciones)
    nodo = app.state.node
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            _, ident = await _emitida(cliente)
            yield cliente, nodo, ident
    finally:
        nodo.blockchain.close()


async def test_qr_no_bloquea_salud_mientras_espera_cadena(qr_pendiente, monkeypatch):
    cliente, nodo, ident = qr_pendiente
    ruta = f"/credentials/{ident}/qr"
    referencia = await cliente.get(ruta)
    assert referencia.status_code == 200
    candado = nodo.blockchain._lock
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
        parche.setattr(nodo.blockchain, "_lock", observado)
        guardia = bucle.run_in_executor(None, retener)
        lectura = None
        try:
            await asyncio.wait_for(tomado.wait(), 5)
            lectura = asyncio.create_task(cliente.get(ruta))
            await asyncio.wait_for(lector.wait(), 5)
            salud = await asyncio.wait_for(cliente.get("/health"), 5)
            assert salud.status_code == 200 and salud.json()["height"] == 0
            assert not liberado.is_set(), "/health esperó el candado de la cadena"
        finally:
            soltar.set()
            await guardia
            if lectura is not None:
                respuesta = await asyncio.wait_for(lectura, 5)

    assert respuesta.status_code == 200 and respuesta.content == referencia.content


async def test_qr_no_bloquea_salud_mientras_codifica_png(qr_pendiente, monkeypatch):
    cliente, _, ident = qr_pendiente
    ruta = f"/credentials/{ident}/qr"
    referencia = await cliente.get(ruta)
    assert referencia.status_code == 200
    hacer_qr = qrcode.make
    bucle = asyncio.get_running_loop()
    codifica = asyncio.Event()
    soltar = Event()
    liberado = Event()

    def imagen_observada(*args, **kwargs):
        imagen = hacer_qr(*args, **kwargs)
        guardar = imagen.save

        def guardar_png(*argumentos, **opciones):
            bucle.call_soon_threadsafe(codifica.set)
            soltar.wait(3)
            liberado.set()
            return guardar(*argumentos, **opciones)

        imagen.save = guardar_png
        return imagen

    with monkeypatch.context() as parche:
        parche.setattr(qrcode, "make", imagen_observada)
        consulta = asyncio.create_task(cliente.get(ruta))
        try:
            await asyncio.wait_for(codifica.wait(), 5)
            salud = await asyncio.wait_for(cliente.get("/health"), 5)
            assert salud.status_code == 200 and salud.json()["height"] == 0
            assert not liberado.is_set(), "/health esperó la codificación de PNG"
        finally:
            soltar.set()
            respuesta = await asyncio.wait_for(consulta, 5)

    assert respuesta.status_code == 200 and respuesta.content == referencia.content


async def test_qr_conserva_el_png_al_confirmar_la_emision(qr_pendiente, monkeypatch):
    cliente, nodo, ident = qr_pendiente
    cadena = nodo.blockchain
    ruta = f"/credentials/{ident}/qr"
    pendiente = await cliente.get(ruta)
    bloque = mine_candidate(cadena)
    escritura_terminada = Event()

    def esperar_escritura():
        assert escritura_terminada.wait(5), "La confirmación del bloque no terminó"

    observado = _CandadoObservado(cadena._lock, esperar_escritura)

    def aplicar_bloque():
        try:
            assert observado.ingreso.wait(5), "El QR no intentó leer la cadena"
            return cadena.add_block(bloque)
        finally:
            escritura_terminada.set()

    with monkeypatch.context() as parche:
        parche.setattr(cadena, "_lock", observado)
        escritura = asyncio.get_running_loop().run_in_executor(None, aplicar_bloque)
        try:
            intercalada = await cliente.get(ruta)
        finally:
            assert await asyncio.wait_for(escritura, 6) == (True, "OK")
    confirmada = await cliente.get(ruta)

    assert pendiente.status_code == confirmada.status_code == 200
    assert intercalada.status_code == 200
    assert pendiente.content == intercalada.content == confirmada.content


@pytest.mark.parametrize(
    ("qr_pendiente", "destino"),
    [
        ({"verifier_base_url": "https://verificador.example/", "public_base_url": "https://nodo.example/"},
         "https://verificador.example"),
        ({"public_base_url": "https://nodo.example/"}, "https://nodo.example"),
        ({}, "http://127.0.0.1"),
    ],
    indirect=["qr_pendiente"],
    ids=["verificador", "base-publica", "origen-del-request"],
)
async def test_qr_preserva_png_destino_ausencia_y_contador(qr_pendiente, destino):
    cliente, nodo, ident = qr_pendiente
    ruta = f"/credentials/{ident}/qr"
    esperado = BytesIO()
    qrcode.make(f"{destino}/verify/{ident}").save(esperado, format="PNG")
    contador = nodo.counters.get("verificaciones_locales")

    pendiente = await cliente.get(ruta)
    assert await _minar_api(cliente) == 1
    confirmada = await cliente.get(ruta)
    for respuesta in (pendiente, confirmada):
        assert respuesta.status_code == 200 and respuesta.headers["content-type"] == "image/png"
        assert respuesta.content.startswith(b"\x89PNG\r\n\x1a\n")
        assert respuesta.content == esperado.getvalue()

    ausente = await cliente.get(f"/credentials/{'0' * 32}/qr")
    assert ausente.status_code == 404 and ausente.json() == {"detail": "Credencial no encontrada"}
    assert nodo.counters.get("verificaciones_locales") == contador
