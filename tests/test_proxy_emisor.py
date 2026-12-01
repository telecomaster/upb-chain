"""Prueba HTTPS de la plantilla con Nginx en un puerto efímero de loopback."""
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from threading import Thread
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
import httpx
import pytest


def _certificado(tmp_path):
    llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nombre = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "credenciales.example")])
    ahora = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre)
            .public_key(llave.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(ahora - timedelta(minutes=1))
            .not_valid_after(ahora + timedelta(minutes=10)).sign(llave, hashes.SHA256()))
    (tmp_path / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "key.pem").write_bytes(llave.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def test_proxy_https_publica_solo_verificacion(tmp_path):
    nginx = os.environ.get("NGINX_BIN") or shutil.which("nginx")
    if nginx is None:
        pytest.skip("Nginx no está instalado. Se puede indicar NGINX_BIN.")

    class NodoFalso(BaseHTTPRequestHandler):
        def do_GET(self):
            salida = json.dumps({"ruta": self.path, "cookie": self.headers.get("Cookie")}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(salida)))
            self.end_headers()
            self.wfile.write(salida)

    with ThreadingHTTPServer(("127.0.0.1", 0), NodoFalso) as nodo, socket.socket() as puerto:
        puerto.bind(("127.0.0.1", 0))
        puerto_https = puerto.getsockname()[1]
        plantilla = Path(__file__).resolve().parents[1] / "deploy/nginx/emisor-openbadge.conf"
        sitio = (plantilla.read_text(encoding="utf-8")
                 .replace("127.0.0.1:8000", f"127.0.0.1:{nodo.server_port}")
                 .replace("listen 443 ssl", f"listen 127.0.0.1:{puerto_https} ssl")
                 .replace("/etc/ssl/upb/fullchain.pem", "cert.pem")
                 .replace("/etc/ssl/upb/privkey.pem", "key.pem")
                 .replace("/var/www/upb-openbadge/revocacion.jwt",
                          (tmp_path / "revocacion.jwt").as_posix()))
        (tmp_path / "revocacion.jwt").write_text("jwt-de-prueba", encoding="utf-8")
        (tmp_path / "logs").mkdir()
        (tmp_path / "temp").mkdir()
        (tmp_path / "nginx.conf").write_text(
            """daemon off;
master_process off;
pid logs/nginx.pid;
error_log stderr;
events {}
http {
    access_log off;
    client_body_temp_path temp/client_body;
    proxy_temp_path temp/proxy;
    fastcgi_temp_path temp/fastcgi;
    uwsgi_temp_path temp/uwsgi;
    scgi_temp_path temp/scgi;
""" + sitio + "\n}", encoding="utf-8")
        _certificado(tmp_path)
        comando = [nginx, "-e", "stderr", "-p", tmp_path.as_posix() + "/", "-c", "nginx.conf"]
        puerto.close()
        validacion = subprocess.run([*comando, "-t"], capture_output=True, text=True, timeout=10)
        assert validacion.returncode == 0, validacion.stderr

        hilo = Thread(target=nodo.serve_forever, daemon=True)
        hilo.start()
        proxy = subprocess.Popen(comando, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            _probar_proxy(puerto_https)
        finally:
            proxy.terminate()
            proxy.wait(timeout=10)
            nodo.shutdown()
            hilo.join(timeout=5)


def _probar_proxy(puerto):
    perfil = "/emisores/upb"
    with httpx.Client(base_url=f"https://127.0.0.1:{puerto}", verify=False, trust_env=False,
                      headers={"Host": "credenciales.example", "Cookie": "privada=ejemplo"}) as cliente:
        limite = time.monotonic() + 8
        while True:
            try:
                assert cliente.get(perfil).status_code == 200
                break
            except httpx.ConnectError:
                if time.monotonic() >= limite:
                    raise
                time.sleep(0.1)

        credencial = "/credentials/verify/" + "a" * 32
        for ruta, interna in ((perfil, perfil), ("/claves/rsa-01.jwk", "/claves/rsa-01.jwk"),
                              ("/.well-known/jwks.json", "/.well-known/jwks.json"),
                              (credencial, "/public" + credencial)):
            respuesta = cliente.get(ruta)
            assert respuesta.status_code == 200
            assert respuesta.json() == {"ruta": interna, "cookie": None}
            assert respuesta.headers["cache-control"] == "no-store"
            assert cliente.head(ruta).status_code == 200
            assert cliente.post(ruta).status_code == 405

        lista = "/estado/revocacion.jwt"
        respuesta = cliente.get(lista)
        assert respuesta.status_code == 200 and respuesta.text == "jwt-de-prueba"
        assert respuesta.headers["content-type"] == "application/vc+jwt"
        assert respuesta.headers["cache-control"] == "no-store"
        assert cliente.head(lista).status_code == 200
        assert cliente.post(lista).status_code == 405

        for ruta in ("/", "/wallet", "/billetera", "/admin", "/blocks/mine", "/metrics", "/data",
                     "/docs", "/public" + credencial, credencial + "/history", "/claves/rsa-01.pem",
                     "/estado/registro.db", "/claves/rsa-01.jwk?x=1", "/emisores/%75pb", "/accounts/estudiante/movements"):
            assert cliente.get(ruta).status_code == 404
        assert cliente.post("/wallet").status_code == 405
        assert cliente.post("/blocks/mine").status_code == 405
        assert cliente.get(perfil, headers={"Host": "otro.example"}).status_code == 404
