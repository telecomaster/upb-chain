"""El verificador de diplomas consulta el estado por el mismo origen privado del QR."""
import asyncio
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import socket
from threading import Thread

import httpx
import pytest
import uvicorn

from blockchain.core.wallet import Wallet
from deploy import explorador_proxy
from scripts.verificar_diploma import main
from tests.helpers import make_app
from tests.test_credentials_chain import _emitir, _minar_api, _registrar, _revocar
from tests.test_proxy_verificador import _esperar


@pytest.mark.integration
@pytest.mark.asyncio
async def test_cli_consulta_emision_y_revocacion_por_el_explorador(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with (
        socket.socket() as escucha,
        ThreadingHTTPServer(("127.0.0.1", 0), explorador_proxy.Explorador) as proxy,
    ):
        escucha.bind(("127.0.0.1", 0))
        puerto = escucha.getsockname()[1]
        monkeypatch.setattr(explorador_proxy, "HTTPConnection",
                            lambda host, _port, timeout: HTTPConnection(host, puerto, timeout=timeout))
        origen = f"http://127.0.0.1:{proxy.server_port}"
        app = make_app(tmp_path, autoridad=Wallet.generate(), mining_difficulty=1,
                       web_profile="academica", verifier_base_url=origen)
        nodo = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        tarea = asyncio.create_task(nodo.serve(sockets=[escucha]))
        hilo = Thread(target=proxy.serve_forever, kwargs={"poll_interval": 0.01})
        hilo.start()
        try:
            async with (
                httpx.AsyncClient(base_url=f"http://127.0.0.1:{puerto}", trust_env=False) as api,
                httpx.AsyncClient(base_url=origen, trust_env=False) as cliente,
            ):
                await _esperar(api, "/health")
                emisor = Wallet.generate()
                await _registrar(api, emisor)
                emision = await _emitir(api, emisor, Wallet.generate())
                assert emision.status_code == 200, emision.text
                cid = emision.json()["credential_id"]
                await _minar_api(api)
                descarga = await api.get(f"/credentials/{cid}/diploma")
                descarga.raise_for_status()
                archivo = tmp_path / "diploma.json"
                archivo.write_bytes(descarga.content)
                args = [str(archivo), "--emisor", emisor.address, "--nodo", origen]
                ruta = f"/credentials/verify/{cid}"

                async def comprobar(estado, codigo, vigente, pendiente):
                    resultado = await asyncio.to_thread(main, args)
                    informe = json.loads(capsys.readouterr().out)
                    assert (resultado, informe["firma"], informe["estado"]) == (
                        codigo, "VERIFICADA", "REVOCACIÓN PENDIENTE" if pendiente else estado)
                    respuesta = await cliente.get(ruta)
                    assert respuesta.json() == {
                        "status": estado, "valid": vigente, "pending_revocation": pendiente,
                        "tx_id": descarga.json()["tx_id"],
                    }
                    assert respuesta.headers["cache-control"] == "no-store"

                await comprobar("CONFIRMED", 0, True, False)
                revocacion = await _revocar(api, emisor, cid)
                assert revocacion.status_code == 200, revocacion.text
                await comprobar("CONFIRMED", 1, True, True)
                await _minar_api(api)
                await comprobar("REVOKED", 1, False, False)
        finally:
            proxy.shutdown()
            hilo.join()
            nodo.should_exit = True
            await asyncio.wait_for(tarea, timeout=10)
