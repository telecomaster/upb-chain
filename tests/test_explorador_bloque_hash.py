"""Consultas del explorador por hash con contención de SQLite y cambio de rama."""
import asyncio
from threading import Event

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.block import GENESIS_TIMESTAMP
from tests.helpers import make_app, mine_candidate


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.mark.parametrize("existe", [True, False], ids=["existente", "ausente"])
async def test_bloque_por_hash_deja_responder_salud_con_sqlite_ocupada(tmp_path, monkeypatch, existe):
    app = make_app(tmp_path, consensus="pow", peers=[])
    cadena = app.state.node.blockchain
    almacen = cadena.store
    genesis = cadena.chain[0]
    hash_bloque = genesis.hash if existe else "f" * 64
    altura_original = almacen.height_of_hash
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

    def observar_consulta(hash_consultado):
        bucle.call_soon_threadsafe(consulta_iniciada.set)
        return altura_original(hash_consultado)

    monkeypatch.setattr(almacen, "height_of_hash", observar_consulta)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as cliente:
            async def consultar_bloque():
                await asyncio.wait_for(candado_tomado.wait(), timeout=10)
                return await cliente.get(f"/blocks/hash/{hash_bloque}")

            retencion = bucle.run_in_executor(None, retener_sqlite)
            consulta = asyncio.create_task(consultar_bloque())
            try:
                await asyncio.wait_for(consulta_iniciada.wait(), timeout=10)
                salud = await cliente.get("/health")
                assert salud.status_code == 200
                assert salud.json()["height"] == 0
                assert not candado_por_soltar.is_set(), "/health esperó la liberación de SQLite"
                assert not consulta.done(), "la consulta terminó con el candado de SQLite retenido"
            finally:
                soltar.set()
                await asyncio.gather(retencion, consulta, return_exceptions=True)

            respuesta = consulta.result()
            assert respuesta.status_code == (200 if existe else 404)
            esperado = genesis.to_dict() if existe else {
                "detail": f"Bloque con hash '{hash_bloque}' no encontrado",
            }
            assert respuesta.json() == esperado
    finally:
        cadena.close()


async def test_bloque_por_hash_descarta_altura_de_una_rama_reemplazada(tmp_path, monkeypatch):
    app = make_app(tmp_path, "destino", consensus="pow", peers=[])
    cadena = app.state.node.blockchain
    fuente = make_app(tmp_path, "fuente", consensus="pow", peers=[]).state.node.blockchain

    def agregar(destino, segundos):
        with monkeypatch.context() as parche:
            parche.setattr(destino, "_next_block_timestamp", lambda: GENESIS_TIMESTAMP + segundos)
            bloque = mine_candidate(destino)
        assert destino.add_block(bloque) == (True, "OK")
        return bloque

    try:
        anterior = agregar(cadena, 10)
        vigente = agregar(fuente, 20)
        agregar(fuente, 30)
        assert anterior.hash != vigente.hash
        rama = [bloque.to_dict() for bloque in fuente.chain]
        altura_original = cadena.store.height_of_hash
        indice_leido = Event()
        reorg_terminada = Event()

        def retener_altura(hash_consultado):
            altura = altura_original(hash_consultado)
            assert altura == 1
            indice_leido.set()
            assert reorg_terminada.wait(10), "la reorganización no terminó"
            return altura

        def adoptar_rama():
            try:
                assert indice_leido.wait(10), "la consulta no leyó el índice"
                return cadena.replace_chain(rama)
            finally:
                reorg_terminada.set()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as cliente:
            ruta_anterior = f"/blocks/hash/{anterior.hash}"
            with monkeypatch.context() as parche:
                parche.setattr(cadena.store, "height_of_hash", retener_altura)
                reemplazo = asyncio.get_running_loop().run_in_executor(None, adoptar_rama)
                try:
                    en_carrera = await cliente.get(ruta_anterior)
                finally:
                    indice_leido.set()
                    assert await reemplazo == (True, "OK")

            for respuesta in (en_carrera, await cliente.get(ruta_anterior)):
                assert respuesta.status_code == 404
                assert respuesta.json() == {"detail": f"Bloque con hash '{anterior.hash}' no encontrado"}

            actual = await cliente.get(f"/blocks/hash/{vigente.hash}")
            assert actual.status_code == 200
            assert actual.json() == vigente.to_dict()
    finally:
        cadena.close()
        fuente.close()
