"""P1-10: concurrencia acotada del benchmark criptográfico por la API."""

import asyncio
from importlib import import_module
import threading

import httpx
import pytest

from tests.helpers import make_app


RUTA = "/security/crypto-benchmark"
PLAZO = 5


@pytest.fixture
def crear_app(tmp_path):
    apps = []

    def crear(nombre, **opciones):
        app = make_app(tmp_path, nombre, **opciones)
        apps.append(app)
        return app

    yield crear
    for app in apps:
        app.state.node.blockchain.close()


def cliente(app, *, propagar_error=True):
    transporte = httpx.ASGITransport(app=app, raise_app_exceptions=propagar_error)
    return httpx.AsyncClient(transport=transporte, base_url="http://127.0.0.1")


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelar", [False, True], ids=["respuesta", "cancelacion"])
async def test_benchmark_acota_el_trabajo_por_nodo(crear_app, monkeypatch, cancelar):
    app = crear_app("cripto")
    otro_nodo = crear_app("independiente")
    bucle = asyncio.get_running_loop()
    hilo_api = threading.get_ident()
    inicio = asyncio.Event()
    fin = asyncio.Event()
    liberar = threading.Event()
    llamadas = []

    def medir(*, iterations):
        llamadas.append(iterations)
        if len(llamadas) == 1:
            bucle.call_soon_threadsafe(inicio.set)
            try:
                assert threading.get_ident() != hilo_api, "El benchmark bloquea el ciclo de la API"
                assert liberar.wait(timeout=3 * PLAZO), "El trabajo de prueba no se liberó"
            finally:
                bucle.call_soon_threadsafe(fin.set)
        return {"iteraciones": iterations}

    monkeypatch.setattr(import_module("api.app"), "benchmark_crypto", medir)
    async with cliente(app) as primero, cliente(otro_nodo) as otro:
        trabajo = asyncio.create_task(primero.get(RUTA))
        try:
            async with asyncio.timeout(PLAZO):
                await inicio.wait()
                if trabajo.done():
                    await trabajo
                salud = await primero.get("/health")
                assert salud.status_code == 200 and salud.json()["status"] == "ok"
                assert not fin.is_set()
                if cancelar:
                    trabajo.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await trabajo

                ocupada = await primero.get(RUTA)
                assert ocupada.status_code == 503
                assert ocupada.headers["Retry-After"] == "1"
                assert llamadas == [5000]

                independiente = await otro.get(RUTA)
                assert independiente.status_code == 200
                assert independiente.json() == {"iteraciones": 5000}
                assert not fin.is_set()

                liberar.set()
                await fin.wait()
                if not cancelar:
                    respuesta = await trabajo
                    assert respuesta.status_code == 200
                    assert respuesta.json() == {"iteraciones": 5000}
                siguiente = await primero.get(RUTA)
                while siguiente.status_code == 503:
                    await asyncio.sleep(0.01)
                    siguiente = await primero.get(RUTA)
                assert siguiente.status_code == 200
                assert siguiente.json() == {"iteraciones": 5000}
                assert llamadas == [5000, 5000, 5000]
        finally:
            liberar.set()
            await asyncio.gather(trabajo, return_exceptions=True)
            if inicio.is_set():
                await asyncio.wait_for(fin.wait(), timeout=PLAZO)


@pytest.mark.asyncio
async def test_benchmark_devuelve_el_cupo_si_falla_el_calculo(crear_app, monkeypatch):
    llamadas = []

    def medir(*, iterations):
        llamadas.append(iterations)
        if len(llamadas) == 1:
            raise RuntimeError("fallo sintético del cálculo")
        return {"iteraciones": iterations}

    monkeypatch.setattr(import_module("api.app"), "benchmark_crypto", medir)
    async with cliente(crear_app("cripto"), propagar_error=False) as http:
        async with asyncio.timeout(PLAZO):
            assert (await http.get(RUTA)).status_code == 500
            recuperada = await http.get(RUTA)
    assert recuperada.status_code == 200
    assert recuperada.json() == {"iteraciones": 5000}
    assert llamadas == [5000, 5000]


@pytest.mark.asyncio
async def test_benchmark_conserva_las_metricas_y_el_perfil(crear_app):
    async with (
        cliente(crear_app("laboratorio", web_profile="laboratorio")) as laboratorio,
        cliente(crear_app("academica", web_profile="academica")) as academica,
    ):
        async with asyncio.timeout(PLAZO):
            assert (await academica.get(RUTA)).status_code == 404
            respuesta = await laboratorio.get(RUTA)

    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert set(datos) == {"sha256", "sha3_256", "blake2b", "ecdsa_sign_verify"}
    for algoritmo, familia in datos.items():
        unidad = "avg_ms" if algoritmo == "ecdsa_sign_verify" else "avg_us"
        assert set(familia) == {"ops_per_sec", unidad}
        assert familia["ops_per_sec"] > 0 and familia[unidad] >= 0
