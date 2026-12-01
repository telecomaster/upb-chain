"""El origen del QR entrega al verificador independiente el estado público del diploma."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess

import httpx
import pytest
import uvicorn

from blockchain.core.wallet import Wallet
from scripts.verificar_diploma import main
from tests.helpers import make_app
from tests.test_credentials_chain import _emitir, _minar_api, _registrar, _revocar


@pytest.mark.integration
@pytest.mark.asyncio
async def test_diploma_por_el_proxy_del_qr(tmp_path, capsys, monkeypatch):
    nginx = os.environ.get("NGINX_BIN") or shutil.which("nginx")
    if nginx is None:
        pytest.skip("Nginx no está instalado. Se puede indicar NGINX_BIN.")
    monkeypatch.setenv("no_proxy", "127.0.0.1")

    with socket.socket() as escucha_nodo, socket.socket() as escucha_proxy:
        escucha_nodo.bind(("127.0.0.1", 0))
        escucha_proxy.bind(("127.0.0.1", 0))
        puerto_nodo = escucha_nodo.getsockname()[1]
        puerto_proxy = escucha_proxy.getsockname()[1]
        origen_publico = f"http://127.0.0.1:{puerto_proxy}"
        app = make_app(tmp_path, autoridad=Wallet.generate(), mining_difficulty=1,
                       web_profile="academica", verifier_base_url=origen_publico)
        nodo = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        tarea_nodo = asyncio.create_task(nodo.serve(sockets=[escucha_nodo]))
        proxy = None
        try:
            escucha_proxy.close()
            comando = _configurar_proxy(nginx, tmp_path, puerto_nodo, puerto_proxy)
            proxy = subprocess.Popen(comando, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            async with (
                httpx.AsyncClient(base_url=f"http://127.0.0.1:{puerto_nodo}", trust_env=False) as lan,
                httpx.AsyncClient(base_url=origen_publico, trust_env=False) as publico,
            ):
                await _esperar(lan, "/health")
                await _esperar(publico, "/")
                await _probar_diploma(lan, publico, tmp_path, capsys)
        finally:
            if proxy is not None:
                if proxy.poll() is None:
                    proxy.terminate()
                proxy.wait(timeout=10)
            nodo.should_exit = True
            await asyncio.wait_for(tarea_nodo, timeout=10)


def _configurar_proxy(nginx, tmp_path, puerto_nodo, puerto_proxy):
    plantilla = Path(__file__).resolve().parents[1] / "deploy/nginx/verificador.conf"
    sitio = (plantilla.read_text(encoding="utf-8")
             .replace("127.0.0.1:8080", f"127.0.0.1:{puerto_proxy}")
             .replace("127.0.0.1:8100", f"127.0.0.1:{puerto_nodo}"))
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
    comando = [nginx, "-e", "stderr", "-p", tmp_path.as_posix() + "/", "-c", "nginx.conf"]
    validacion = subprocess.run([*comando, "-t"], capture_output=True, text=True, timeout=10)
    assert validacion.returncode == 0, validacion.stderr
    return comando


async def _esperar(cliente, ruta):
    async with asyncio.timeout(8):
        while True:
            try:
                if (await cliente.get(ruta)).status_code == 200:
                    return
            except httpx.ConnectError:
                pass
            await asyncio.sleep(0.05)


async def _probar_diploma(lan, publico, tmp_path, capsys):
    emisor, estudiante = Wallet.generate(), Wallet.generate()
    await _registrar(lan, emisor)
    emision = await _emitir(lan, emisor, estudiante)
    assert emision.status_code == 200, emision.text
    cid = emision.json()["credential_id"]
    await _minar_api(lan)
    descarga = await lan.get(f"/credentials/{cid}/diploma")
    assert descarga.status_code == 200
    archivo = tmp_path / "diploma.json"
    archivo.write_bytes(descarga.content)
    pagina = await publico.get(f"/verify/{cid}")
    assert pagina.status_code == 200 and "VÁLIDA" in pagina.text
    busqueda = await publico.get("/verify", params={"id": cid.upper()})
    assert busqueda.status_code == 303 and busqueda.headers["location"] == f"/verify/{cid}"
    args = [str(archivo), "--emisor", emisor.address]
    assert main(args) == 3
    salida = json.loads(capsys.readouterr().out)
    assert (salida["firma"], salida["estado"]) == ("VERIFICADA", "DESCONOCIDO")

    args += ["--nodo", str(publico.base_url)]
    codigo = await asyncio.to_thread(main, args)
    salida = json.loads(capsys.readouterr().out)
    assert (codigo, salida["firma"], salida["estado"]) == (0, "VERIFICADA", "CONFIRMED")
    prefijo = "/credentials/verify/"
    ruta = prefijo + cid
    estado = await publico.get(ruta)
    assert estado.json() == {
        "status": "CONFIRMED", "valid": True, "pending_revocation": False,
        "tx_id": descarga.json()["tx_id"],
    }
    assert estado.headers["cache-control"] == "no-store"
    assert (await publico.head(ruta)).status_code == 200
    assert (await publico.post(ruta)).status_code == 405
    for excluida in ("/public" + ruta, ruta + "/history", ruta + "?vista=completa",
                      prefijo + "A" + cid[1:], prefijo + f"%{ord(cid[0]):02X}" + cid[1:],
                      f"/credentials/{cid}/diploma", "/billetera", "/accounts/estudiante/movements"):
        assert (await publico.get(excluida)).status_code == 404, excluida

    revocacion = await _revocar(lan, emisor, cid)
    assert revocacion.status_code == 200, revocacion.text
    codigo = await asyncio.to_thread(main, args)
    salida = json.loads(capsys.readouterr().out)
    assert (codigo, salida["firma"], salida["estado"]) == (1, "VERIFICADA", "REVOCACIÓN PENDIENTE")
    await _minar_api(lan)
    codigo = await asyncio.to_thread(main, args)
    salida = json.loads(capsys.readouterr().out)
    assert (codigo, salida["firma"], salida["estado"]) == (1, "VERIFICADA", "REVOKED")
