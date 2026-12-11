"""Las estadísticas HTTP reflejan una sola vista de la cadena canónica."""
import asyncio
import sqlite3
import time
from contextlib import asynccontextmanager
from threading import Event

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.transaction import create_vote_transaction
from blockchain.core.wallet import Wallet
from tests.helpers import make_app


@asynccontextmanager
async def _nodo(tmp_path, nombre, modo="fast"):
    app = make_app(
        tmp_path, nombre, consensus="pow", peers=[], admin_api_key="",
        revalidate_on_start=modo, snapshot_interval=1,
    )
    cadena = app.state.node.blockchain
    transporte = ASGITransport(app=app, client=("127.0.0.1", 12345))
    try:
        async with AsyncClient(transport=transporte, base_url="http://localhost") as cliente:
            yield cliente, cadena
    finally:
        cadena.close()


async def _admitir_voto(cliente):
    billetera = Wallet.generate()
    tx = create_vote_transaction(
        billetera.address, "prueba-stats", "A", billetera.private_key_hex, nonce=1,
    )
    respuesta = await cliente.post("/transactions", json=tx.to_dict())
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["tx_id"] == tx.tx_id


async def _confirmar(cliente, cantidad):
    respuesta = await cliente.post("/blocks/mine")
    assert respuesta.status_code == 200, respuesta.text
    assert len(respuesta.json()["block"]["transactions"]) == cantidad


async def _comprobar(cliente, cadena, recorridos, *, altura, total, pendientes):
    conexion = cadena.store._conn
    consultas = []
    conexion.set_trace_callback(consultas.append)
    try:
        respuesta = await cliente.get("/stats")
    finally:
        conexion.set_trace_callback(None)

    assert respuesta.status_code == 200, respuesta.text
    datos = respuesta.json()["chain"]
    assert datos["height"] == altura
    assert datos["total_blocks"] == altura + 1
    assert datos["total_transactions"] == total
    assert datos["pending_transactions"] == pendientes
    assert datos["last_block_hash"] == cadena.last_block.hash

    for consulta in consultas:
        if not consulta.lstrip().upper().startswith(("SELECT ", "WITH ")):
            continue
        for _, _, _, plan in conexion.execute("EXPLAIN QUERY PLAN " + consulta):
            palabras = plan.lower().split()
            if palabras[0] == "scan" and {"blocks", "txs"}.intersection(palabras[1:]):
                recorridos.append((altura, consulta, plan))


def _fallar_al_indexar(*args):
    raise sqlite3.OperationalError("fallo simulado")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_stats_cuenta_transacciones_canonicas_sin_recorrer_el_historial(tmp_path, monkeypatch):
    recorridos = []
    async with (
        _nodo(tmp_path, "destino") as (cliente, cadena),
        _nodo(tmp_path, "fuente") as (otro, fuente),
    ):
        await _comprobar(cliente, cadena, recorridos, altura=0, total=1, pendientes=0)
        for _ in range(3):
            await _admitir_voto(cliente)
        await _comprobar(cliente, cadena, recorridos, altura=0, total=1, pendientes=3)

        with monkeypatch.context() as parche:
            parche.setattr(cadena.store, "_insert_txs", _fallar_al_indexar)
            fallido = await cliente.post("/blocks/mine")
            assert fallido.status_code == 409, fallido.text
            assert "fallo simulado" in fallido.json()["detail"]
        await _comprobar(cliente, cadena, recorridos, altura=0, total=1, pendientes=3)

        await _confirmar(cliente, 3)
        await _comprobar(cliente, cadena, recorridos, altura=1, total=4, pendientes=0)

        for _ in range(2):
            await _admitir_voto(otro)
            await _confirmar(otro, 1)
        nueva = [bloque.to_dict() for bloque in fuente.chain]
        with monkeypatch.context() as parche:
            parche.setattr(cadena.store, "_insert_txs", _fallar_al_indexar)
            ok, motivo = cadena.replace_chain(nueva)
            assert not ok and "fallo simulado" in motivo
        await _comprobar(cliente, cadena, recorridos, altura=1, total=4, pendientes=0)

        ok, motivo = cadena.replace_chain(nueva)
        assert ok, motivo
        assert cadena.last_block.hash == nueva[-1]["hash"]
        # Los tres votos huérfanos se readmiten, pero ya no están confirmados.
        await _comprobar(cliente, cadena, recorridos, altura=2, total=3, pendientes=3)

    for modo in ("fast", "full"):
        async with _nodo(tmp_path, "destino", modo) as (cliente, cadena):
            await _comprobar(cliente, cadena, recorridos, altura=2, total=3, pendientes=3)

    assert not recorridos, f"GET /stats recorrió el historial: {recorridos}"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_stats_informa_dificultad_de_la_misma_punta_durante_reajuste(tmp_path, monkeypatch):
    async with _nodo(tmp_path, "reajuste") as (cliente, cadena):
        inicio = time.time() - 15
        monkeypatch.setattr(cadena, "_next_block_timestamp", lambda: inicio + cadena.height)
        for _ in range(9):
            await _admitir_voto(cliente)
            await _confirmar(cliente, 1)
        await _admitir_voto(cliente)

        anterior = (9, cadena.last_block.hash, 1)

        def vista(respuesta):
            assert respuesta.status_code == 200, respuesta.text
            datos = respuesta.json()
            assert "difficulty_bits" not in datos["chain"]
            return (
                datos["chain"]["height"],
                datos["chain"]["last_block_hash"],
                datos["mining"]["difficulty_bits"],
            )

        assert vista(await cliente.get("/stats")) == anterior

        bucle = asyncio.get_running_loop()
        consulta_iniciada = asyncio.Event()
        vista_leida = asyncio.Event()
        continuar = Event()
        get_stats = cadena.get_stats

        def leer_y_esperar(*args, **kwargs):
            bucle.call_soon_threadsafe(consulta_iniciada.set)
            datos = get_stats(*args, **kwargs)
            bucle.call_soon_threadsafe(vista_leida.set)
            assert continuar.wait(timeout=10), "No se liberó la consulta de estadísticas"
            return datos

        with monkeypatch.context() as parche:
            parche.setattr(cadena, "get_stats", leer_y_esperar)
            consulta = asyncio.create_task(cliente.get("/stats"))
            try:
                with cadena._lock:
                    await asyncio.wait_for(consulta_iniciada.wait(), timeout=5)
                    salud = await asyncio.wait_for(cliente.get("/health"), timeout=5)
                    assert salud.status_code == 200, salud.text
                    assert not vista_leida.is_set()
                await asyncio.wait_for(vista_leida.wait(), timeout=5)
                await _confirmar(cliente, 1)
            finally:
                continuar.set()
                durante = await consulta

        assert vista(durante) == anterior
        assert vista(await cliente.get("/stats")) == (10, cadena.last_block.hash, 3)
