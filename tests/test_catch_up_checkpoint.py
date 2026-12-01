"""Acota el mantenimiento del WAL durante una puesta al día por P2P (P0-5)."""

import time

import pytest

from api.cliente_asgi import ClienteASGI
from blockchain.consensus.proof_of_work import ProofOfWork
from blockchain.network.node import MSG_GET_BLOCKS, MSG_GET_HASHES
from tests.helpers import bloques_en_disco, make_app


@pytest.mark.parametrize(("total", "corte", "trunca"), [
    (1, None, False),
    (50, None, False),
    (51, None, True),
    (51, 7, False),
], ids=["incremental", "limite", "descarga-grande", "parcial-y-reanudada"])
def test_puesta_al_dia_acota_checkpoint_segun_bloques_confirmados(
    tmp_path, monkeypatch, total, corte, trunca,
):
    app = make_app(tmp_path, "local")
    local = app.state.node
    fuente = make_app(tmp_path, "fuente").state.node
    cadena, origen = local.blockchain, fuente.blockchain
    pedidos, anuncios, checkpoints = [], [], []
    publicar = local.events.publish

    def responder(_host, _port, mensaje):
        if mensaje["type"] == MSG_GET_HASHES:
            return fuente.p2p._hashes_reply(mensaje)
        assert mensaje["type"] == MSG_GET_BLOCKS
        pedidos.append(mensaje["from"])
        if mensaje["from"] == corte:
            return {}
        return fuente.p2p._blocks_reply(mensaje)

    def registrar_anuncio(tipo, contenido):
        if tipo == "block":
            anuncios.append((contenido["index"], contenido["hash"]))
        publicar(tipo, contenido)

    def registrar_sentencia(sentencia):
        if sentencia == "PRAGMA wal_checkpoint(TRUNCATE)":
            checkpoints.append(cadena.height)

    def comprobar_punta(altura):
        consulta = cliente.get("/stats")
        assert consulta.status_code == 200
        resumen = consulta.json()["chain"]
        hash_esperado = origen.chain[altura].hash
        assert (resumen["height"], resumen["last_block_hash"]) == (altura, hash_esperado)
        assert [bloque["hash"] for bloque in bloques_en_disco(tmp_path / "local")] == [
            bloque.hash for bloque in origen.chain[:altura + 1]
        ]
        assert anuncios == [(indice, origen.chain[indice].hash) for indice in range(1, altura + 1)]

    try:
        base = time.time() - 2000
        for indice in range(1, total + 1):
            candidato = origen.create_candidate_block()
            candidato.header.timestamp = base + 20 * indice
            dificultad = candidato.header.difficulty
            resultado = ProofOfWork(difficulty=dificultad).mine(
                candidato, timeout=1, difficulty=dificultad,
            )
            assert resultado is not None
            assert origen.add_block(resultado.block) == (True, "OK")

        cliente = ClienteASGI(app)
        # Sustituye el transporte y el corte de red. Los dos extremos usan handlers reales.
        monkeypatch.setattr(local.p2p, "_request", responder)
        monkeypatch.setattr(local.p2p, "_BLOCKS_PER_MSG", 3)
        monkeypatch.setattr(local.events, "publish", registrar_anuncio)
        cadena.store._conn.set_trace_callback(registrar_sentencia)
        direccion_sintetica = "127.0.0.1:12345"
        assert local.p2p.sync_with(direccion_sintetica)
        if corte is not None:
            assert pedidos == [1, 4, 7]
            comprobar_punta(6)
            corte = None
            pedidos.clear()
            assert local.p2p.sync_with(direccion_sintetica)
            assert pedidos == list(range(7, total + 1, 3))
        else:
            assert pedidos == list(range(1, total + 1, 3))
        comprobar_punta(total)

        pedidos.clear()
        assert not local.p2p.sync_with(direccion_sintetica)
        assert pedidos == []
        comprobar_punta(total)
        assert checkpoints == ([total] if trunca else [])
    finally:
        cadena.close()
        origen.close()
