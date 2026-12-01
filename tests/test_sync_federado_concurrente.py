"""Regresiones ASGI de la difusión federada con pares sintéticos."""

import asyncio
import threading
from time import time
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from ai.anomaly.detector import TransactionAnomalyDetector
from blockchain.core.transaction import Transaction, TransactionType
from blockchain.core.wallet import Wallet
from blockchain.network.node import MSG_AI_SUMMARY
from tests.helpers import make_app


ESPERA = 8
ESPERA_ENVIO = 5


@pytest.fixture
def aplicaciones(tmp_path):
    apps = []

    def crear(nombre, federada="on"):
        app = make_app(tmp_path, nombre, admin_api_key="", federated_ai=federada)
        apps.append(app)
        return app

    yield crear
    for app in apps:
        app.state.node.blockchain.close()


def _cliente(app):
    transporte = ASGITransport(app=app, client=("127.0.0.1", 123))
    return AsyncClient(transport=transporte, base_url="http://127.0.0.1")


async def _confirmar(cliente, cartera, nonce):
    tx = Transaction(
        TransactionType.DATA_RECORD, cartera.address, "REGISTRO-SINTETICO",
        {"grupo": nonce}, timestamp=time() - 1, fee=0, nonce=nonce,
    )
    tx.sign(cartera.private_key_hex)
    registro = await cliente.post("/transactions", json=tx.to_dict())
    assert registro.status_code == 200, registro.text
    minado = await cliente.post("/blocks/mine")
    assert minado.status_code == 200, minado.text
    assert [t["tx_id"] for t in minado.json()["block"]["transactions"]] == [
        registro.json()["tx_id"],
    ]


async def _entrenar_inicial(cliente, nodo, monkeypatch):
    monkeypatch.setattr(TransactionAnomalyDetector, "MIN_SAMPLES", 2)
    cartera = Wallet.generate()
    await _confirmar(cliente, cartera, nonce=1)
    respuesta = await cliente.post("/ai/train")
    assert respuesta.status_code == 200 and respuesta.json()["trained"], respuesta.text
    return cartera, nodo.federated.local()


@pytest.mark.asyncio
async def test_sync_federado_conserva_los_dos_conflictos(aplicaciones):
    async with _cliente(aplicaciones("apagada", federada="off")) as cliente:
        respuesta = await cliente.post("/ai/federated/sync")
        assert respuesta.status_code == 409
        assert respuesta.json() == {"detail": "IA federada apagada (FEDERATED_AI=on)"}

    async with _cliente(aplicaciones("sin-modelo")) as cliente:
        respuesta = await cliente.post("/ai/federated/sync")
        assert respuesta.status_code == 409
        assert respuesta.json() == {
            "detail": "Entrena el detector (POST /ai/train) antes de sincronizar",
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("entrenamiento_primero", [False, True], ids=["sync-primero", "ajuste-primero"])
async def test_sync_federado_deja_avanzar_salud_y_entrega_el_resumen_nuevo_al_final(
    aplicaciones, monkeypatch, entrenamiento_primero,
):
    app = aplicaciones("nodo")
    nodo = app.state.node
    receptores = {puerto: aplicaciones(f"par-{puerto}").state.node for puerto in (1, 2)}
    bucle = asyncio.get_running_loop()
    primer_envio = asyncio.Event()
    ajuste_iniciado = asyncio.Event()
    local_nuevo = asyncio.Event()
    nuevo_a_un_par = asyncio.Event()
    liberar_envio = threading.Event()
    liberar_ajuste = threading.Event()
    envio_agoto_espera = threading.Event()
    entregas = {1: [], 2: []}
    solicitud_sync = solicitud_train = None

    async with _cliente(app) as cliente:
        cartera, anterior = await _entrenar_inicial(cliente, nodo, monkeypatch)
        await _confirmar(cliente, cartera, nonce=2)

        def enviar(host, puerto, mensaje, *, expect_reply):
            assert (host, expect_reply, mensaje["type"]) == ("127.0.0.1", False, MSG_AI_SUMMARY)
            data = mensaje["data"]
            assert data["node_id"] == nodo.settings.node_id
            if data["n"] == anterior["n"] and puerto == 1:
                bucle.call_soon_threadsafe(primer_envio.set)
                if not liberar_envio.wait(ESPERA_ENVIO):
                    envio_agoto_espera.set()
            receptores[puerto].on_ai_message(mensaje["type"], data["node_id"], data)
            entregas[puerto].append(data["n"])
            if data["n"] > anterior["n"]:
                bucle.call_soon_threadsafe(nuevo_a_un_par.set)

        publicar = nodo.federated.set_local

        def publicar_observado(resumen):
            publicar(resumen)
            if resumen["n"] > anterior["n"]:
                bucle.call_soon_threadsafe(local_nuevo.set)

        ajustar = TransactionAnomalyDetector.fit_features

        def ajustar_retenido(self, features):
            bucle.call_soon_threadsafe(ajuste_iniciado.set)
            assert liberar_ajuste.wait(ESPERA_ENVIO)
            return ajustar(self, features)

        pares = [SimpleNamespace(host="127.0.0.1", port=puerto) for puerto in receptores]
        monkeypatch.setattr(nodo.p2p, "active_peers", lambda: pares)
        monkeypatch.setattr(nodo.p2p, "_request", enviar)
        monkeypatch.setattr(nodo.federated, "set_local", publicar_observado)
        try:
            if entrenamiento_primero:
                monkeypatch.setattr(TransactionAnomalyDetector, "fit_features", ajustar_retenido)
                solicitud_train = asyncio.create_task(cliente.post("/ai/train"))
                await asyncio.wait_for(ajuste_iniciado.wait(), ESPERA)

            solicitud_sync = asyncio.create_task(cliente.post("/ai/federated/sync"))
            await asyncio.wait_for(primer_envio.wait(), ESPERA)
            salud = await cliente.get("/health")
            assert salud.status_code == 200
            assert not envio_agoto_espera.is_set(), "GET /health esperó a que terminara el envío"

            liberar_ajuste.set()
            if solicitud_train is None:
                solicitud_train = asyncio.create_task(cliente.post("/ai/train"))
            await asyncio.wait_for(local_nuevo.wait(), ESPERA)
            estado = await cliente.get("/ai/federated")
            assert estado.status_code == 200
            nuevo = estado.json()["local"]
            assert nuevo["n"] == anterior["n"] + 1
            assert not envio_agoto_espera.is_set(), "La publicación local esperó al par anterior"

            # Una difusión sin ordenar puede adelantar la entrega nueva mientras el envío
            # anterior sigue retenido. El mismo caso también admite que los envíos hagan cola.
            try:
                await asyncio.wait_for(nuevo_a_un_par.wait(), timeout=0.75)
            except TimeoutError:
                pass
            liberar_envio.set()
            sincronizacion, entrenamiento = await asyncio.wait_for(
                asyncio.gather(solicitud_sync, solicitud_train), ESPERA,
            )
        finally:
            liberar_ajuste.set()
            liberar_envio.set()
            tareas = [t for t in (solicitud_sync, solicitud_train) if t is not None]
            await asyncio.wait_for(asyncio.gather(*tareas, return_exceptions=True), ESPERA)

    assert sincronizacion.status_code == entrenamiento.status_code == 200
    assert sincronizacion.json() == {"enviados": 2, "resumen": anterior}
    assert entrenamiento.json()["trained"]
    assert entrenamiento.json()["federado"] == 2
    assert not envio_agoto_espera.is_set()
    for puerto, receptor in receptores.items():
        recibido = receptor.federated.estado()["pares"][nodo.settings.node_id]
        assert recibido["n"] == nuevo["n"], entregas[puerto]
        assert recibido["mediana"] == nuevo["mediana"]
        assert recibido["mad"] == nuevo["mad"]


@pytest.mark.asyncio
async def test_sync_federado_conserva_cupo_hasta_terminar_un_envio_cancelado(
    aplicaciones, monkeypatch,
):
    app = aplicaciones("nodo")
    nodo = app.state.node
    bucle = asyncio.get_running_loop()
    envio_iniciado = asyncio.Event()
    liberar_envio = threading.Event()
    primer_envio = threading.Event()
    entregas = []

    def enviar(host, puerto, mensaje, *, expect_reply):
        assert (host, puerto, expect_reply) == ("127.0.0.1", 1, False)
        if not primer_envio.is_set():
            primer_envio.set()
            bucle.call_soon_threadsafe(envio_iniciado.set)
            liberar_envio.wait(ESPERA_ENVIO)
        entregas.append(mensaje["type"])

    async with _cliente(app) as cliente:
        _, resumen = await _entrenar_inicial(cliente, nodo, monkeypatch)
        par = SimpleNamespace(host="127.0.0.1", port=1)
        monkeypatch.setattr(nodo.p2p, "active_peers", lambda: [par])
        monkeypatch.setattr(nodo.p2p, "_request", enviar)
        solicitud = asyncio.create_task(cliente.post("/ai/federated/sync"))
        try:
            await asyncio.wait_for(envio_iniciado.wait(), ESPERA)
            ocupado = await cliente.post("/ai/federated/sync")
            assert ocupado.status_code == 503
            assert ocupado.headers["Retry-After"] == "1"
            assert solicitud.cancel()
            with pytest.raises(asyncio.CancelledError):
                await solicitud
            ocupado_tras_cancelar = await cliente.post("/ai/federated/sync")
            assert ocupado_tras_cancelar.status_code == 503
            assert ocupado_tras_cancelar.headers["Retry-After"] == "1"
        finally:
            liberar_envio.set()
            await asyncio.gather(solicitud, return_exceptions=True)

        async def reintentar():
            while True:
                respuesta = await cliente.post("/ai/federated/sync")
                if respuesta.status_code != 503:
                    return respuesta
                await asyncio.sleep(0.01)

        respuesta = await asyncio.wait_for(reintentar(), ESPERA)

    assert respuesta.status_code == 200
    assert respuesta.json() == {"enviados": 1, "resumen": resumen}
    assert entregas == [MSG_AI_SUMMARY, MSG_AI_SUMMARY]


@pytest.mark.asyncio
@pytest.mark.parametrize("conexion", [False, True], ids=["periodicos", "conexion"])
async def test_cierre_espera_reenvios_y_reabre_al_arrancar(tmp_path, monkeypatch, conexion):
    app = make_app(tmp_path, federated_ai="on", federated_resync_blocks=1)
    nodo = app.state.node
    detenido = threading.Event()
    iniciado = threading.Event()
    liberar = threading.Event()
    llamadas = []

    def enviar(*_):
        llamadas.append(detenido.is_set())
        iniciado.set()
        assert liberar.wait(timeout=8)
        return 1

    monkeypatch.setattr(nodo.p2p, "start", lambda: None)
    monkeypatch.setattr(nodo.p2p, "stop", detenido.set)
    monkeypatch.setattr(nodo.federated, "local", lambda: {"n": 3})
    monkeypatch.setattr(nodo.p2p, "broadcast_ai", enviar)
    monkeypatch.setattr(nodo.p2p, "send_ai", enviar)
    ciclo = app.router.lifespan_context(app)
    await ciclo.__aenter__()
    try:
        bloque = nodo.blockchain.chain[0].to_dict()
        if conexion:
            tarea = asyncio.create_task(asyncio.to_thread(nodo.p2p.on_peer_connected, "localhost", 1))
        else:
            for altura in (1, 2):
                bloque["header"]["index"] = altura
                nodo.announce_block(bloque)
        assert await asyncio.to_thread(iniciado.wait, 3)
        cierre = asyncio.create_task(ciclo.__aexit__(None, None, None))
        try:
            assert not await asyncio.to_thread(detenido.wait, 0.2)
        finally:
            liberar.set()
            await asyncio.wait_for(cierre, 5)
        assert detenido.is_set()
        if conexion:
            assert await tarea == 1
        assert llamadas == ([False] if conexion else [False, False])
        assert nodo.p2p.on_peer_connected("localhost", 1) == 0
        detenido.clear()
        async with app.router.lifespan_context(app):
            assert nodo.p2p.on_peer_connected("localhost", 1) == 1
    finally:
        liberar.set()
        nodo.blockchain.close()
