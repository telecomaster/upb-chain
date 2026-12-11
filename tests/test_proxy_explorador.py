"""Comprueba la búsqueda y la consulta del diploma a través del proxy HTTP."""

import json
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from deploy import explorador_proxy
from blockchain.contracts.credential import credential_id_of_tx
from blockchain.core.transaction import create_credential_transaction
from blockchain.core.wallet import Wallet
from scripts.verificar_diploma import main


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

    def crear(ruta, destino, codigo=303, estado=None, consultas=None):
        class Nodo(BaseHTTPRequestHandler):
            def do_GET(self):
                if consultas is not None:
                    consultas.append(self.path)
                if self.path == ruta:
                    self.send_response(codigo)
                    if destino is not None:
                        self.send_header("Location", destino)
                    self.end_headers()
                    if estado is not None:
                        self.wfile.write(json.dumps(estado).encode("utf-8"))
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


def test_cli_consulta_solo_el_estado_publico_del_diploma(proxy, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    emisor = Wallet.generate()
    tx = create_credential_transaction(
        emisor.address, Wallet.generate().address,
        {"program": "Ensayo", "degree": "Prueba", "issue_date": "2026-01-01",
         "credential_type": "CERTIFICATION", "student_name": "Titular ficticio"},
        emisor.private_key_hex, nonce=1,
    )
    archivo = tmp_path / "diploma.json"
    archivo.write_text(json.dumps(tx.to_dict()), encoding="utf-8")
    cid = credential_id_of_tx(tx.to_dict())
    ruta = f"/credentials/verify/{cid}"
    publica = "/public" + ruta
    consultas = []
    estado = {"status": "CONFIRMED", "valid": True, "tx_id": tx.tx_id, "pending_revocation": False}
    origen = proxy(publica, None, codigo=200, estado=estado, consultas=consultas)
    args = [str(archivo), "--emisor", emisor.address, "--nodo", origen]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["estado"] == "CONFIRMED"
    estado.update(status="REVOKED", valid=False)
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["estado"] == "REVOKED"
    with httpx.Client(base_url=origen, trust_env=False) as cliente:
        respuesta = cliente.get(ruta)
        assert respuesta.json() == estado
        assert respuesta.headers["cache-control"] == "no-store"
        for excluida in (publica, ruta + "?vista=completa", ruta + "/history", ruta + "0",
                         "/credentials/verify/" + "A" * 32, f"/credentials/{cid}/diploma"):
            assert cliente.get(excluida).status_code == 404
        assert cliente.post(ruta).status_code == 501
    assert consultas == [publica] * 3
