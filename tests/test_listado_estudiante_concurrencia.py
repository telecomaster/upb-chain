"""La billetera puede consultar diplomas mientras el nodo responde a salud."""
import asyncio
from pathlib import Path
from threading import Event

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.contracts.openbadge_svg import ruta_svg
from blockchain.core.wallet import Wallet
from tests.helpers import make_app
from tests.test_credentials_chain import _datos, _emitir, _minar_api, _registrar, _revocar


@pytest.mark.integration
@pytest.mark.asyncio
async def test_listado_estudiante_no_bloquea_salud_al_consultar_openbadge(tmp_path, monkeypatch):
    app = make_app(tmp_path, autoridad=Wallet.generate(), consensus="pow", peers=[])
    nodo = app.state.node
    emisor, estudiante = Wallet.generate(), Wallet.generate()
    ruta = f"/credentials/student/{estudiante.address}"

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            await _registrar(cliente, emisor)
            emitidas = []
            for datos in (
                _datos(degree="Diploma activo"),
                _datos(degree="Diploma vencido", expiry_date="2001-01-01"),
                _datos(degree="Diploma revocado"),
            ):
                emision = await _emitir(cliente, emisor, estudiante, datos)
                assert emision.status_code == 200, emision.text
                emitidas.append(emision.json())
            pendiente = await cliente.get(ruta)
            assert pendiente.status_code == 200
            assert pendiente.json() == {"credentials": []}
            assert await _minar_api(cliente) == 1
            revocar = await _revocar(cliente, emisor, emitidas[2]["credential_id"])
            assert revocar.status_code == 200, revocar.text
            assert await _minar_api(cliente) == 2

            archivo = ruta_svg(nodo.settings.data_dir, emitidas[0]["tx_id"])
            archivo.parent.mkdir()
            archivo.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
            referencia = await cliente.get(ruta)
            assert referencia.status_code == 200, referencia.text
            filas = referencia.json()["credentials"]
            assert [(fila["credential_id"], fila["tx_hash"]) for fila in filas] == [
                (emision["credential_id"], emision["tx_id"]) for emision in emitidas
            ]
            assert [fila["status"] for fila in filas] == ["ACTIVE", "EXPIRED", "REVOKED"]
            assert [fila["openbadge_available"] for fila in filas] == [True, False, False]

            bucle = asyncio.get_running_loop()
            consultando_metadatos = asyncio.Event()
            soltar = Event()
            termino_la_espera = Event()
            stat = Path.stat

            def observar_metadatos(path, *args, **kwargs):
                if path == archivo:
                    bucle.call_soon_threadsafe(consultando_metadatos.set)
                    soltar.wait(3)
                    termino_la_espera.set()
                return stat(path, *args, **kwargs)

            with monkeypatch.context() as observador:
                observador.setattr(Path, "stat", observar_metadatos)
                consulta = asyncio.create_task(cliente.get(ruta))
                try:
                    await asyncio.wait_for(consultando_metadatos.wait(), 5)
                    salud = await cliente.get("/health")
                    assert salud.status_code == 200
                    assert salud.json()["height"] == 2
                    assert not termino_la_espera.is_set(), "/health esperó los metadatos del Open Badge"
                finally:
                    soltar.set()
                    respuesta = await asyncio.wait_for(consulta, 5)

            assert respuesta.status_code == 200
            assert respuesta.content == referencia.content
    finally:
        nodo.blockchain.close()
