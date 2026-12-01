"""La descarga del diploma permite el progreso de la API durante la espera de SQLite."""
import asyncio
from threading import Event

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.transaction import Transaction
from blockchain.core.wallet import Wallet
from tests.helpers import make_app
from tests.test_pruebas_merkle_cache import _admitir, _voto
from tests.test_vc_export import _confirmada, _emitir, _minar_api, client, nodo


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
_NO_CONFIRMADA = {"detail": "Credencial no confirmada en la cadena"}


async def test_diploma_deja_responder_salud_con_sqlite_ocupada(client, nodo, monkeypatch):
    cadena = nodo.node.blockchain
    try:
        emisor, _, cid, _ = await _confirmada(client, nodo)
        ruta = f"/credentials/{cid}/diploma"
        original = await client.get(ruta)
        assert original.status_code == 200
        assert original.headers["content-type"] == "application/json"
        assert original.headers["content-disposition"] == f'attachment; filename="diploma-{cid}.json"'
        pendiente = await _emitir(client, emisor, Wallet.generate())
        assert pendiente.status_code == 200, pendiente.text

        almacen = cadena.store
        buscar = almacen.find_tx
        tx_id = original.json()["tx_id"]
        bucle = asyncio.get_running_loop()
        candado_tomado = asyncio.Event()
        consulta_iniciada = asyncio.Event()
        soltar = Event()
        por_soltar = Event()

        def retener():
            with almacen._lock:
                bucle.call_soon_threadsafe(candado_tomado.set)
                soltar.wait(5)
                por_soltar.set()

        def observar(id_buscado):
            assert id_buscado == tx_id
            bucle.call_soon_threadsafe(consulta_iniciada.set)
            return buscar(id_buscado)

        async def descargar():
            await asyncio.wait_for(candado_tomado.wait(), timeout=10)
            return await client.get(ruta)

        with monkeypatch.context() as parche:
            parche.setattr(almacen, "find_tx", observar)
            retencion = bucle.run_in_executor(None, retener)
            consulta = asyncio.create_task(descargar())
            try:
                await asyncio.wait_for(consulta_iniciada.wait(), timeout=10)
                salud = await client.get("/health")
                assert salud.status_code == 200
                assert salud.json()["height"] == 1
                assert not por_soltar.is_set(), "/health esperó a que se liberara SQLite"
                assert not consulta.done(), "la descarga terminó durante la retención de SQLite"
            finally:
                soltar.set()
                await asyncio.gather(retencion, consulta, return_exceptions=True)

        descarga = consulta.result()
        assert descarga.status_code == 200
        assert descarga.headers == original.headers
        assert descarga.content == original.content
        assert Transaction.from_dict(descarga.json()).verify_signature(emisor.public_key_hex)
        for no_confirmada in (pendiente.json()["credential_id"], "0" * 32):
            error = await client.get(f"/credentials/{no_confirmada}/diploma")
            assert error.status_code == 404
            assert error.json() == _NO_CONFIRMADA
    finally:
        cadena.close()


async def test_diploma_descarta_una_posicion_antigua_durante_reorganizacion(
    client, nodo, tmp_path, monkeypatch,
):
    cadena = nodo.node.blockchain
    app_par = make_app(tmp_path, "par", autoridad=nodo.autoridad)
    par = app_par.state.node.blockchain
    try:
        emisor, _, _, _ = await _confirmada(client, nodo)
        assert par.replace_chain([b.to_dict() for b in cadena.chain]) == (True, "OK")
        emision = await _emitir(client, emisor, Wallet.generate())
        assert emision.status_code == 200, emision.text
        await _minar_api(client)
        ruta = f"/credentials/{emision.json()['credential_id']}/diploma"
        original = await client.get(ruta)
        assert original.status_code == 200
        tx = original.json()
        altura, posicion = cadena.store.find_tx(tx["tx_id"])
        otro_voto, extension = _voto("A"), _voto("B")
        async with AsyncClient(transport=ASGITransport(app=app_par),
                               base_url="http://127.0.0.1") as cliente_par:
            await _admitir(cliente_par, otro_voto, tx)
            await _minar_api(cliente_par)
            await _admitir(cliente_par, extension)
            await _minar_api(cliente_par)
        assert par.chain[altura].transactions[posicion]["tx_id"] == otro_voto["tx_id"]
        rama = [b.to_dict() for b in par.chain]
        buscar = cadena.store.find_tx

        def leer_indice_y_reorganizar(id_buscado):
            antigua = buscar(id_buscado)
            assert antigua == (altura, posicion)
            assert cadena.replace_chain(rama) == (True, "OK")
            return antigua

        with monkeypatch.context() as parche:
            parche.setattr(cadena.store, "find_tx", leer_indice_y_reorganizar)
            simultanea = await client.get(ruta)

        assert simultanea.status_code == 404
        assert simultanea.json() == _NO_CONFIRMADA
        vigente = await client.get(ruta)
        assert vigente.status_code == 200
        assert vigente.content == original.content
        assert vigente.headers == original.headers
    finally:
        cadena.close()
        par.close()
