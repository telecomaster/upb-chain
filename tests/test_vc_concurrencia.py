"""La exportación de VC espera el estado y el índice sin detener la API."""
import asyncio
from threading import Event

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.wallet import Wallet
from tests.helpers import make_app
from tests.test_pruebas_merkle_cache import _admitir, _voto
from tests.test_vc_export import (
    _confirmada, _emitir, _fallos, _minar_api, _verificar, client, nodo,
)


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
_NO_CONFIRMADA = {"detail": "Credencial no confirmada en la cadena"}


@pytest.mark.parametrize("recurso", ["sqlite", "cadena"])
async def test_vc_deja_responder_salud_durante_la_exportacion(client, nodo, monkeypatch, recurso):
    cadena = nodo.node.blockchain
    try:
        emisor, _, cid, _ = await _confirmada(client, nodo)
        ruta = f"/credentials/{cid}/vc"
        original = await client.get(ruta)
        assert original.status_code == 200
        tx_id = original.json()["evidence"][0]["txId"]
        pendiente = await _emitir(client, emisor, Wallet.generate())
        assert pendiente.status_code == 200, pendiente.text

        objeto, metodo = ((cadena.store, "find_tx") if recurso == "sqlite"
                          else (cadena, "pending_dicts"))
        consultar = getattr(objeto, metodo)
        bucle = asyncio.get_running_loop()
        candado_tomado = asyncio.Event()
        consulta_iniciada = asyncio.Event()
        soltar = Event()
        por_soltar = Event()

        def retener():
            with objeto._lock:
                bucle.call_soon_threadsafe(candado_tomado.set)
                soltar.wait(5)
                por_soltar.set()

        def observar(*args):
            if recurso == "sqlite":
                assert args == (tx_id,)
            bucle.call_soon_threadsafe(consulta_iniciada.set)
            return consultar(*args)

        async def exportar():
            await asyncio.wait_for(candado_tomado.wait(), timeout=10)
            return await client.get(ruta)

        with monkeypatch.context() as parche:
            parche.setattr(objeto, metodo, observar)
            retencion = bucle.run_in_executor(None, retener)
            consulta = asyncio.create_task(exportar())
            try:
                await asyncio.wait_for(consulta_iniciada.wait(), timeout=10)
                salud = await client.get("/health")
                assert salud.status_code == 200
                assert salud.json()["height"] == 1
                assert not por_soltar.is_set(), f"/health esperó a que se liberara el candado de {recurso}"
                assert not consulta.done(), "la exportación terminó durante la retención del candado"
            finally:
                soltar.set()
                await asyncio.gather(retencion, consulta, return_exceptions=True)

        respuesta = consulta.result()
        assert respuesta.status_code == 200
        assert respuesta.content == original.content
        assert _fallos(await _verificar(respuesta.json(), client)) == []
        for no_confirmada in (pendiente.json()["credential_id"], "0" * 32):
            error = await client.get(f"/credentials/{no_confirmada}/vc")
            assert error.status_code == 404
            assert error.json() == _NO_CONFIRMADA
    finally:
        cadena.close()


async def test_vc_descarta_una_posicion_antigua_durante_reorganizacion(client, nodo, tmp_path,
                                                                     monkeypatch):
    cadena = nodo.node.blockchain
    app_par = make_app(tmp_path, "par", autoridad=nodo.autoridad)
    par = app_par.state.node.blockchain
    try:
        emisor, _, _, _ = await _confirmada(client, nodo)
        assert par.replace_chain([b.to_dict() for b in cadena.chain]) == (True, "OK")
        emision = await _emitir(client, emisor, Wallet.generate())
        assert emision.status_code == 200, emision.text
        await _minar_api(client)
        ruta = f"/credentials/{emision.json()['credential_id']}/vc"
        original = await client.get(ruta)
        assert original.status_code == 200
        evidencia = original.json()["evidence"][0]
        tx_id = evidencia["txId"]
        altura, posicion = cadena.store.find_tx(tx_id)
        tx = cadena.chain[altura].transactions[posicion]
        reemplazo, extension = _voto("A"), _voto("B")
        async with AsyncClient(transport=ASGITransport(app=app_par),
                               base_url="http://127.0.0.1") as cliente_par:
            await _admitir(cliente_par, reemplazo, tx)
            await _minar_api(cliente_par)
            await _admitir(cliente_par, extension)
            await _minar_api(cliente_par)
        assert par.chain[altura].transactions[posicion]["tx_id"] == reemplazo["tx_id"]
        rama = [b.to_dict() for b in par.chain]
        buscar = cadena.store.find_tx
        indice_leido = Event()
        reorg_terminada = Event()

        def retener_indice(id_buscado):
            assert id_buscado == tx_id
            antigua = buscar(id_buscado)
            assert antigua == (altura, posicion)
            indice_leido.set()
            assert reorg_terminada.wait(10), "la reorganización no terminó"
            return antigua

        def adoptar_rama():
            try:
                assert indice_leido.wait(10), "la consulta no leyó el índice"
                return cadena.replace_chain(rama)
            finally:
                reorg_terminada.set()

        with monkeypatch.context() as parche:
            parche.setattr(cadena.store, "find_tx", retener_indice)
            cambio = asyncio.get_running_loop().run_in_executor(None, adoptar_rama)
            try:
                simultanea = await client.get(ruta)
            finally:
                indice_leido.set()
                assert await cambio == (True, "OK")

        assert simultanea.status_code == 404
        assert simultanea.json() == {"detail": "Credencial sin ancla en la cadena"}
        vigente = await client.get(ruta)
        assert vigente.status_code == 200
        vc = vigente.json()
        actual = vc["evidence"][0]
        assert actual["txId"] == tx_id
        assert actual["blockHash"] == par.chain[altura].hash != evidencia["blockHash"]
        assert actual["merkleProof"] != evidencia["merkleProof"]
        assert _fallos(await _verificar(vc, client)) == []
    finally:
        cadena.close()
        par.close()
