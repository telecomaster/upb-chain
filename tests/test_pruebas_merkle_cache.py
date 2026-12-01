"""Reutilización y vigencia de las pruebas Merkle servidas por el nodo (P2-2)."""
import hashlib
import json
from contextlib import asynccontextmanager

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core import merkle
from blockchain.core.transaction import Transaction, TransactionType
from blockchain.core.wallet import Wallet
from tests.helpers import make_app

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@asynccontextmanager
async def _nodo(tmp_path, nombre):
    app = make_app(tmp_path, nombre, consensus="pow", peers=[], admin_api_key="")
    transporte = ASGITransport(app=app, client=("127.0.0.1", 12345))
    try:
        async with AsyncClient(transport=transporte, base_url="http://localhost") as cliente:
            yield cliente, app.state.node.blockchain
    finally:
        app.state.node.blockchain.close()


def _voto(etiqueta):
    billetera = Wallet.generate()
    tx = Transaction(type=TransactionType.VOTE, sender=billetera.address, recipient="VOTACION",
                     payload={"election_id": "pruebas-merkle", "choice": etiqueta}, nonce=1)
    tx.sign(billetera.private_key_hex)
    return tx.to_dict()


async def _admitir(cliente, *txs):
    for tx in txs:
        respuesta = await cliente.post("/transactions", json=tx)
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["tx_id"] == tx["tx_id"]


async def _minar(cliente):
    respuesta = await cliente.post("/blocks/mine")
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()["block"]


def _ruta(tx):
    return f"/tx/{tx['tx_id']}/proof"


async def _prueba(cliente, bloque, tx):
    respuesta = await cliente.get(_ruta(tx))
    assert respuesta.status_code == 200, respuesta.text
    prueba = respuesta.json()
    indice = bloque["header"]["index"]
    raiz = bloque["header"]["merkle_root"]
    tx_confirmada = next(t for t in bloque["transactions"] if t["tx_id"] == tx["tx_id"])
    hoja = hashlib.sha256(json.dumps(tx_confirmada, sort_keys=True).encode()).hexdigest()
    assert prueba["tx_id"] == tx["tx_id"]
    assert prueba["block_index"] == indice
    assert prueba["block_hash"] == bloque["hash"]
    assert prueba["merkle_root"] == raiz
    assert prueba["leaf"] == hoja
    assert merkle.verify_proof(hoja, prueba["proof"], raiz)
    return prueba


async def test_reutiliza_arbol_impar_y_solo_conserva_un_bloque_por_nodo(tmp_path, monkeypatch):
    async with _nodo(tmp_path, "a") as (a, cadena_a), _nodo(tmp_path, "b") as (b, cadena_b):
        primera, segunda, impar, otra = [_voto(opcion) for opcion in "ABCD"]
        await _admitir(a, primera, segunda, impar)
        bloque_uno = await _minar(a)
        await _admitir(a, otra)
        bloque_dos = await _minar(a)
        ok, motivo = cadena_b.replace_chain([bloque.to_dict() for bloque in cadena_a.chain])
        assert ok, motivo
        assert [tx["tx_id"] for tx in bloque_uno["transactions"]] == [
            tx["tx_id"] for tx in (primera, segunda, impar)]

        hojas = []
        sha256 = merkle._sha256_hex

        def contar(texto):
            if texto.startswith("{"):
                hojas.append(json.loads(texto)["tx_id"])
            return sha256(texto)

        monkeypatch.setattr(merkle, "_sha256_hex", contar)
        esperado = [tx["tx_id"] for tx in bloque_uno["transactions"]]
        prueba_impar = await _prueba(a, bloque_uno, impar)
        assert prueba_impar["proof"][0] == {"hash": prueba_impar["leaf"], "position": "right"}
        assert hojas == esperado

        await _prueba(a, bloque_uno, primera)
        assert hojas == esperado, "otra prueba del mismo bloque debe reutilizar las hojas"

        await _prueba(b, bloque_uno, segunda)
        assert hojas == esperado * 2, "cada nodo calcula su propio árbol"

        await _prueba(a, bloque_dos, otra)
        assert hojas == esperado * 2 + [otra["tx_id"]]
        await _prueba(a, bloque_uno, segunda)
        assert hojas == esperado * 2 + [otra["tx_id"]] + esperado

        await _prueba(b, bloque_uno, primera)
        assert hojas == esperado * 2 + [otra["tx_id"]] + esperado


async def test_prueba_sigue_el_bloque_canonico_y_la_tx_readmitida(tmp_path):
    async with _nodo(tmp_path, "a") as (a, cadena_a), _nodo(tmp_path, "b") as (b, cadena_b):
        compartida, readmitida, nueva, extension = [_voto(opcion) for opcion in "ABCD"]
        await _admitir(a, compartida, readmitida)
        descartado = await _minar(a)
        prueba_anterior = await _prueba(a, descartado, compartida)
        await _prueba(a, descartado, readmitida)

        await _admitir(b, nueva, compartida)
        reemplazo = await _minar(b)
        await _admitir(b, extension)
        await _minar(b)
        ok, motivo = cadena_a.replace_chain([bloque.to_dict() for bloque in cadena_b.chain])
        assert ok, motivo

        respuesta = await a.get(f"/blocks/{descartado['header']['index']}")
        assert respuesta.status_code == 200, respuesta.text
        canonico = respuesta.json()
        assert canonico["hash"] == reemplazo["hash"] != descartado["hash"]
        prueba_actual = await _prueba(a, canonico, compartida)
        assert prueba_actual["proof"] != prueba_anterior["proof"]
        assert prueba_actual["merkle_root"] != prueba_anterior["merkle_root"]
        await _prueba(a, canonico, nueva)

        respuesta = await a.get(_ruta(readmitida))
        assert respuesta.status_code == 404
        assert respuesta.json()["detail"] == "Transacción pendiente: aún no está en un bloque, sin prueba"
        pendientes = (await a.get("/transactions/pending")).json()["transactions"]
        assert [tx["tx_id"] for tx in pendientes] == [readmitida["tx_id"]]

        respuesta = await a.get("/tx/" + "0" * 64 + "/proof")
        assert respuesta.status_code == 404
        assert respuesta.json()["detail"] == "Transacción no encontrada"

        confirmado = await _minar(a)
        assert confirmado["header"]["index"] == 3
        await _prueba(a, confirmado, readmitida)
