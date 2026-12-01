"""La consulta indexada de pruebas Merkle permite el progreso de la API."""
import asyncio
from threading import Event

import pytest

from tests.test_pruebas_merkle_cache import _admitir, _minar, _nodo, _prueba, _ruta, _voto


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_PENDIENTE = {"detail": "Transacción pendiente: aún no está en un bloque, sin prueba"}
_AUSENTE = {"detail": "Transacción no encontrada"}


@pytest.mark.parametrize("estado", ["confirmada", "pendiente", "ausente"])
async def test_prueba_deja_responder_salud_con_sqlite_ocupada(tmp_path, monkeypatch, estado):
    async with _nodo(tmp_path, "contencion") as (cliente, cadena):
        confirmada, hermana, pendiente = (_voto(voto) for voto in "ABC")
        await _admitir(cliente, confirmada, hermana)
        bloque = await _minar(cliente)
        prueba = await _prueba(cliente, bloque, confirmada)
        await _admitir(cliente, pendiente)
        ruta, codigo, cuerpo = {
            "confirmada": (_ruta(confirmada), 200, prueba),
            "pendiente": (_ruta(pendiente), 404, _PENDIENTE),
            "ausente": ("/tx/" + "0" * 64 + "/proof", 404, _AUSENTE),
        }[estado]

        almacen = cadena.store
        buscar = almacen.find_tx
        bucle = asyncio.get_running_loop()
        candado_tomado = asyncio.Event()
        consulta_iniciada = asyncio.Event()
        soltar = Event()
        candado_por_soltar = Event()

        def retener_sqlite():
            with almacen._lock:
                bucle.call_soon_threadsafe(candado_tomado.set)
                soltar.wait(5)
                candado_por_soltar.set()

        def observar_busqueda(tx_id):
            bucle.call_soon_threadsafe(consulta_iniciada.set)
            return buscar(tx_id)

        async def consultar_prueba():
            await asyncio.wait_for(candado_tomado.wait(), timeout=10)
            return await cliente.get(ruta)

        monkeypatch.setattr(almacen, "find_tx", observar_busqueda)
        retencion = bucle.run_in_executor(None, retener_sqlite)
        consulta = asyncio.create_task(consultar_prueba())
        try:
            await asyncio.wait_for(consulta_iniciada.wait(), timeout=10)
            salud = await cliente.get("/health")
            assert salud.status_code == 200
            assert salud.json()["height"] == bloque["header"]["index"]
            assert not candado_por_soltar.is_set(), "/health esperó la liberación de SQLite"
            assert not consulta.done(), "la consulta terminó con el candado de SQLite retenido"
        finally:
            soltar.set()
            await asyncio.gather(retencion, consulta, return_exceptions=True)

        respuesta = consulta.result()
        assert respuesta.status_code == codigo
        assert respuesta.json() == cuerpo


async def test_prueba_descarta_una_posicion_de_la_rama_reemplazada(tmp_path, monkeypatch):
    async with _nodo(tmp_path, "destino") as (cliente, cadena), _nodo(tmp_path, "fuente") as (origen, fuente):
        compartida, readmitida, nueva, extension = (_voto(voto) for voto in "ABCD")
        await _admitir(cliente, compartida, readmitida)
        bloque_anterior = await _minar(cliente)
        anterior = await _prueba(cliente, bloque_anterior, compartida)
        await _prueba(cliente, bloque_anterior, readmitida)

        await _admitir(origen, nueva, compartida)
        reemplazo = await _minar(origen)
        await _admitir(origen, extension)
        await _minar(origen)
        rama = [bloque.to_dict() for bloque in fuente.chain]

        buscar = cadena.store.find_tx
        indice_leido = Event()
        reorg_terminada = Event()

        def retener_indice(tx_id):
            loc = buscar(tx_id)
            assert loc == (1, 1)
            indice_leido.set()
            assert reorg_terminada.wait(10), "la reorganización no terminó"
            return loc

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
                simultanea = await cliente.get(_ruta(readmitida))
            finally:
                indice_leido.set()
                assert await cambio == (True, "OK")

        for respuesta in (simultanea, await cliente.get(_ruta(readmitida))):
            assert respuesta.status_code == 404
            assert respuesta.json() == _PENDIENTE

        actual = await _prueba(cliente, reemplazo, compartida)
        assert actual["block_hash"] != anterior["block_hash"]
        assert actual["merkle_root"] != anterior["merkle_root"]
