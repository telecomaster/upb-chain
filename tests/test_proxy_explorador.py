"""Comprueba la redirección de la búsqueda a través del proxy HTTP."""

from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from deploy import explorador_proxy


CREDENCIAL = "ab" * 16
BUSQUEDA = f"/verify?id={CREDENCIAL.upper()}"
DESTINO = f"/verify/{CREDENCIAL}"


@pytest.fixture
def proxy(monkeypatch):
    servidores = []

    def arrancar(manejador):
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), manejador)
        hilo = Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.01})
        hilo.start()
        servidores.append((servidor, hilo))
        return servidor.server_port

    def crear(ruta, destino, codigo=303):
        class Nodo(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == ruta:
                    self.send_response(codigo)
                    if destino is not None:
                        self.send_header("Location", destino)
                    self.end_headers()
                elif self.path == DESTINO:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"Ficha de la credencial")
                else:
                    self.send_error(404)

        puerto = arrancar(Nodo)
        monkeypatch.setattr(
            explorador_proxy, "HTTPConnection",
            lambda host, _port, timeout: HTTPConnection(host, puerto, timeout=timeout),
        )
        return f"http://127.0.0.1:{arrancar(explorador_proxy.Explorador)}"

    yield crear

    for servidor, hilo in reversed(servidores):
        servidor.shutdown()
        servidor.server_close()
        hilo.join()


def test_busqueda_redirige_a_la_misma_credencial_en_el_proxy(proxy):
    with httpx.Client(base_url=proxy(BUSQUEDA, DESTINO), trust_env=False) as cliente:
        respuesta = cliente.get(BUSQUEDA, follow_redirects=True)
        assert respuesta.status_code == 200
        assert respuesta.url == cliente.base_url.join(DESTINO)
        assert respuesta.history[0].status_code == 303
        assert respuesta.text == "Ficha de la credencial"


@pytest.mark.parametrize(("ruta", "destino", "codigo"), [
    (BUSQUEDA, None, 303),
    (BUSQUEDA, f"https://example.invalid{DESTINO}", 303),
    (BUSQUEDA, f"//example.invalid{DESTINO}", 303),
    (BUSQUEDA, f"{DESTINO}?otro=1", 303),
    (BUSQUEDA, f"/verify/{'cd' * 16}", 303),
    ("/stats", DESTINO, 303),
    (BUSQUEDA, DESTINO, 302),
])
def test_rechaza_redirecciones_inesperadas(proxy, ruta, destino, codigo):
    with httpx.Client(base_url=proxy(ruta, destino, codigo), trust_env=False) as cliente:
        respuesta = cliente.get(ruta)
        assert respuesta.status_code == 502
        assert "location" not in respuesta.headers
