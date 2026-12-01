"""El estado federado de la API usa una sola captura de sus resúmenes."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from httpx import ASGITransport, AsyncClient

from ai.anomaly import federated
from ai.anomaly.detector import TYPE_MAP, TransactionAnomalyDetector
from blockchain.network.node import MSG_AI_SUMMARY
from tests.helpers import make_app


class _LockObservado:
    """Conserva el lock real y observa sus adquisiciones por el hilo lector."""

    def __init__(self, lock, tras_liberar=None):
        self.lock = lock
        self.lector = threading.get_ident()
        self.lector_dentro = False
        self.adquisiciones = 0
        self.tras_liberar = tras_liberar

    def __enter__(self):
        resultado = self.lock.__enter__()
        if threading.get_ident() == self.lector:
            self.adquisiciones += 1
            self.lector_dentro = True
        return resultado

    def __exit__(self, *args):
        resultado = self.lock.__exit__(*args)
        if threading.get_ident() == self.lector:
            self.lector_dentro = False
            if self.tras_liberar is not None and self.adquisiciones == 1:
                self.tras_liberar()
        return resultado


def _resumen(muestras, mediana):
    return federated.construir_resumen(
        [mediana] * 9, [1] * 9, muestras, TYPE_MAP,
        TransactionAnomalyDetector.MODEL_VERSION,
    )


@pytest.fixture
def app_federada(tmp_path):
    app = make_app(tmp_path, federated_ai="on", peers=[])
    nodo = app.state.node
    nodo.federated.set_local(_resumen(100, 1))
    nodo.on_ai_message(MSG_AI_SUMMARY, "par-sintetico", _resumen(10, 2))
    try:
        yield app
    finally:
        nodo.blockchain.close()


async def _estado(cliente):
    respuesta = await cliente.get("/ai/federated")
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


@pytest.mark.asyncio
async def test_estado_federado_coherente_al_actualizar_un_resumen(app_federada, monkeypatch):
    nodo = app_federada.state.node
    inicio = threading.Event()
    terminado = threading.Event()

    def actualizar():
        try:
            assert inicio.wait(timeout=3)
            nodo.on_ai_message(MSG_AI_SUMMARY, "par-sintetico", _resumen(25, 4))
        finally:
            terminado.set()

    def tras_liberar():
        inicio.set()
        assert terminado.wait(timeout=3), "El receptor no publicó el resumen nuevo"

    transporte = ASGITransport(app=app_federada)
    async with AsyncClient(transport=transporte, base_url="http://127.0.0.1") as cliente:
        antes = await _estado(cliente)
        lock = _LockObservado(nodo.federated._lock, tras_liberar)
        with monkeypatch.context() as cambios, ThreadPoolExecutor(max_workers=1) as ejecutor:
            cambios.setattr(nodo.federated, "_lock", lock)
            escritor = ejecutor.submit(actualizar)
            try:
                intercalada = await _estado(cliente)
                assert terminado.is_set(), "La lectura no se intercaló con la actualización"
            finally:
                inicio.set()
                escritor.result(timeout=4)
        despues = await _estado(cliente)

    assert antes["local"]["n"] == despues["local"]["n"] == 100
    assert antes["pares"]["par-sintetico"]["n"] == 10
    assert antes["referencia"]["n"] == 110
    assert despues["pares"]["par-sintetico"]["n"] == 25
    assert despues["referencia"]["n"] == 125
    assert intercalada in (antes, despues)


@pytest.mark.asyncio
async def test_estado_federado_agrega_fuera_de_una_sola_captura(app_federada, monkeypatch):
    estado_federado = app_federada.state.node.federated
    lock = _LockObservado(estado_federado._lock)
    monkeypatch.setattr(estado_federado, "_lock", lock)
    agregar = federated.agregar
    propiedad_al_agregar = []

    def agregar_observado(resumenes):
        propiedad_al_agregar.append(lock.lector_dentro)
        return agregar(resumenes)

    monkeypatch.setattr(federated, "agregar", agregar_observado)
    transporte = ASGITransport(app=app_federada)
    async with AsyncClient(transport=transporte, base_url="http://127.0.0.1") as cliente:
        estado = await _estado(cliente)

    assert estado["enabled"] is True
    assert estado["referencia"] == agregar([_resumen(100, 1), _resumen(10, 2)])
    assert (lock.adquisiciones, propiedad_al_agregar) == (1, [False])
