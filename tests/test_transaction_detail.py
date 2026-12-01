"""El detalle de una transacción permite atender otras consultas durante la lectura de SQLite."""
import asyncio
from threading import Event

import pytest

from tests.test_pruebas_merkle_cache import _admitir, _minar, _nodo, _voto


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_AUSENTE = {"detail": "Transacción no encontrada"}


def _ruta_detalle(tx_id):
    return f"/transactions/{tx_id}"


def _confirmada(tx, altura):
    return {**tx, "block": altura, "confirmed": True}


@pytest.mark.parametrize("estado", ["confirmada", "pendiente", "ausente"])
async def test_detalle_deja_responder_salud_con_sqlite_ocupada(tmp_path, monkeypatch, estado):
    async with _nodo(tmp_path, "contencion") as (cliente, cadena):
        confirmada, pendiente = (_voto(opcion) for opcion in "AB")
        await _admitir(cliente, confirmada)
        bloque = await _minar(cliente)
        await _admitir(cliente, pendiente)
        altura = bloque["header"]["index"]
        tx_id, codigo, cuerpo = {
            "confirmada": (confirmada["tx_id"], 200, _confirmada(confirmada, altura)),
            "pendiente": (pendiente["tx_id"], 404, _AUSENTE),
            "ausente": ("0" * 64, 404, _AUSENTE),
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

        def observar_busqueda(id_consultado):
            bucle.call_soon_threadsafe(consulta_iniciada.set)
            return buscar(id_consultado)

        async def consultar_detalle():
            await asyncio.wait_for(candado_tomado.wait(), timeout=10)
            return await cliente.get(_ruta_detalle(tx_id))

        monkeypatch.setattr(almacen, "find_tx", observar_busqueda)
        retencion = bucle.run_in_executor(None, retener_sqlite)
        consulta = asyncio.create_task(consultar_detalle())
        try:
            await asyncio.wait_for(consulta_iniciada.wait(), timeout=10)
            salud = await cliente.get("/health")
            assert salud.status_code == 200
            assert salud.json()["height"] == altura
            assert not candado_por_soltar.is_set(), "/health esperó la liberación de SQLite"
            assert not consulta.done(), "el detalle respondió con el candado de SQLite retenido"
        finally:
            soltar.set()
            await asyncio.gather(retencion, consulta, return_exceptions=True)

        respuesta = consulta.result()
        assert respuesta.status_code == codigo
        assert respuesta.json() == cuerpo


async def test_detalle_descarta_indice_de_una_rama_reemplazada(tmp_path, monkeypatch):
    async with _nodo(tmp_path, "destino") as (cliente, cadena), _nodo(tmp_path, "fuente") as (origen, fuente):
        compartida, descartada, nueva, vecina = (_voto(opcion) for opcion in "ABCD")
        await _admitir(cliente, compartida, descartada)
        anterior = await _minar(cliente)
        assert anterior["transactions"][1] == descartada
        ruta_descartada = _ruta_detalle(descartada["tx_id"])
        previa = await cliente.get(ruta_descartada)
        assert previa.status_code == 200
        assert previa.json() == _confirmada(descartada, 1)

        await _admitir(origen, nueva, vecina)
        reemplazo = await _minar(origen)
        assert reemplazo["transactions"][1] == vecina
        await _admitir(origen, compartida)
        await _minar(origen)
        rama = [bloque.to_dict() for bloque in fuente.chain]

        buscar = cadena.store.find_tx
        indice_leido, reorg_terminada = Event(), Event()

        def retener_indice(tx_id):
            assert tx_id == descartada["tx_id"]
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
                simultanea = await cliente.get(ruta_descartada)
            finally:
                indice_leido.set()
                assert await cambio == (True, "OK")

        for respuesta in (simultanea, await cliente.get(ruta_descartada)):
            assert respuesta.status_code == 404
            assert respuesta.json() == _AUSENTE

        for tx, altura in ((compartida, 2), (vecina, 1)):
            actual = await cliente.get(_ruta_detalle(tx["tx_id"]))
            assert actual.status_code == 200
            assert actual.json() == _confirmada(tx, altura)
