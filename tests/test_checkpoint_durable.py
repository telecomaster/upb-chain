"""Persistencia y publicación de una reorganización cuando SQLite devuelve un error."""

import logging
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from api.cliente_asgi import ClienteASGI
from blockchain.consensus.proof_of_work import ProofOfWork
from tests.helpers import bloques_en_disco, make_app


def _agregar_bloque(cadena, timestamp):
    candidato = cadena.create_candidate_block()
    candidato.header.timestamp = timestamp
    dificultad = candidato.header.difficulty
    resultado = ProofOfWork(difficulty=dificultad).mine(
        candidato, timeout=1, difficulty=dificultad,
    )
    assert resultado is not None
    assert cadena.add_block(resultado.block) == (True, "OK")


def _rama_sintetica(tmp_path, base):
    fuente = make_app(tmp_path, "fuente").state.node.blockchain
    try:
        for indice in range(1, 52):
            _agregar_bloque(fuente, base + 20 * indice)
        return [bloque.to_dict() for bloque in fuente.chain]
    finally:
        fuente.close()


@pytest.mark.parametrize("falla_checkpoint", [False, True], ids=["escritura", "checkpoint"])
def test_reorganizacion_distingue_escritura_de_checkpoint(
    tmp_path, monkeypatch, caplog, falla_checkpoint,
):
    app = make_app(tmp_path, "local")
    nodo = app.state.node
    cadena = nodo.blockchain
    checkpoints = []
    eventos = []
    publicar = nodo.events.publish

    def autorizar(accion, argumento, *_):
        if (accion, argumento) == (sqlite3.SQLITE_PRAGMA, "wal_checkpoint"):
            checkpoints.append(argumento)
            if falla_checkpoint:
                return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def registrar_evento(tipo, contenido):
        if tipo == "reorg":
            eventos.append((contenido, cadena.height, cadena.last_block.hash))
        publicar(tipo, contenido)

    try:
        base = time.time() - 2000
        _agregar_bloque(cadena, base + 10)
        rama = _rama_sintetica(tmp_path, base)
        assert cadena.last_block.hash != rama[1]["hash"]
        hashes = ([bloque["hash"] for bloque in rama] if falla_checkpoint
                  else [bloque.hash for bloque in cadena.chain])
        altura = len(hashes) - 1
        hash_punta = hashes[-1]

        monkeypatch.setattr(nodo.events, "publish", registrar_evento)
        conexion = cadena.store._conn
        if not falla_checkpoint:
            # Aborta después del borrado de la rama local y de insertar el primer bloque nuevo.
            conexion.execute("""
                CREATE TEMP TRIGGER abortar_reemplazo BEFORE INSERT ON blocks
                WHEN NEW.height = 2
                BEGIN SELECT RAISE(ABORT, 'fallo de escritura simulado'); END
            """)
        conexion.set_authorizer(autorizar)
        try:
            ok, motivo = cadena.replace_chain(rama)
        finally:
            conexion.set_authorizer(None)

        assert [bloque["hash"] for bloque in bloques_en_disco(tmp_path / "local")] == hashes
        assert checkpoints == (["wal_checkpoint"] if falla_checkpoint else [])
        if falla_checkpoint:
            assert (ok, motivo) == (True, "OK")
            assert eventos == [({"fork_height": 0, "dropped": 1, "added": 51}, altura, hash_punta)]
        else:
            assert not ok and "fallo de escritura simulado" in motivo
            assert eventos == []
        assert (cadena.height, cadena.last_block.hash) == (altura, hash_punta)

        avisos = [registro for registro in caplog.records
                  if registro.levelno == logging.WARNING and "compactar el WAL" in registro.message]
        assert len(avisos) == int(falla_checkpoint)
        if falla_checkpoint:
            assert avisos[0].exc_info is not None
            assert isinstance(avisos[0].exc_info[1], sqlite3.Error)

        cliente = ClienteASGI(app)
        respuesta = cliente.get(f"/blocks/{altura}")
        assert respuesta.status_code == 200
        assert respuesta.json()["hash"] == hash_punta
        if not falla_checkpoint:
            assert cliente.get("/blocks/51").status_code == 404
    finally:
        cadena.close()

    reabierta = make_app(tmp_path, "local")
    cadena_reabierta = reabierta.state.node.blockchain
    try:
        assert (cadena_reabierta.height, cadena_reabierta.last_block.hash) == (altura, hash_punta)
        respuesta = ClienteASGI(reabierta).get(f"/blocks/{altura}")
        assert respuesta.status_code == 200
        assert respuesta.json()["hash"] == hash_punta
    finally:
        cadena_reabierta.close()


def test_stats_lee_rama_adoptada_durante_checkpoint(tmp_path, monkeypatch):
    app = make_app(tmp_path, "local")
    cadena = app.state.node.blockchain
    empezo_checkpoint = Event()
    continuar_checkpoint = Event()
    checkpoint = cadena.store.checkpoint

    def checkpoint_en_pausa():
        empezo_checkpoint.set()
        assert continuar_checkpoint.wait(15), "el test no liberó el checkpoint"
        checkpoint()

    try:
        rama = _rama_sintetica(tmp_path, time.time() - 2000)
        monkeypatch.setattr(cadena.store, "checkpoint", checkpoint_en_pausa)
        cliente = ClienteASGI(app)
        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            reemplazo = ejecutor.submit(cadena.replace_chain, rama)
            try:
                assert empezo_checkpoint.wait(5), "la reorganización no llegó al checkpoint"
                consulta = ejecutor.submit(cliente.get, "/stats")
                respuesta = consulta.result(timeout=5)
                assert respuesta.status_code == 200
                resumen = respuesta.json()["chain"]
                assert (resumen["height"], resumen["last_block_hash"]) == (51, rama[-1]["hash"])
            finally:
                continuar_checkpoint.set()
            assert reemplazo.result(timeout=5) == (True, "OK")
    finally:
        cadena.close()
