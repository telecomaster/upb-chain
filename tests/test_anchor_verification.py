"""Verificación de recibos Bitcoin reales y de una cadena UPB de prueba por HTTP."""

import hashlib
import json
from pathlib import Path

import httpx
import pytest

from blockchain.anchor_verification import cargar_referencia, verificar_ots
from blockchain.anchoring import MAGIC, TAG_BITCOIN, construir_ots
from scripts.verificar_anclaje import main
from tests.helpers import make_app, mine_and_add
from tests.test_anclaje import CAL_A, RESP_A

FIXTURES = Path(__file__).parent / "fixtures"
RECIBO = FIXTURES / "bitcoin-358391.ots"
REFERENCIA = FIXTURES / "bitcoin-358391.json"
DIGEST = hashlib.sha256(b"Hello World!\n").hexdigest()
HASH_BITCOIN = "000000000000000003e892881a8cdcdc117c06d444057c98b6f04a9ee75a2319"


def test_cli_verifica_el_ejemplo_oficial_sin_red(capsys):
    """Fixture de opentimestamps-client, examples/hello-world.txt.ots, revisión f3a9e92."""
    assert main([str(RECIBO), "--digest", DIGEST, "--referencia", str(REFERENCIA)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "status": "verified", "height": 358391, "hash": HASH_BITCOIN,
    }
    assert main([str(RECIBO), "--digest", DIGEST]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "unverifiable"


def test_rechaza_digest_altura_raiz_y_estructura_incorrectos():
    prueba = RECIBO.read_bytes()
    referencia = cargar_referencia(REFERENCIA)
    hash_fijado, raiz = referencia[358391]
    assert verificar_ots(prueba, "ab" * 32, referencia)["reason"] == "invalid_proof"
    for invalida in (prueba[:-1], prueba + b"\x00", prueba[:len(MAGIC) + 34] + b"\xff" * 200):
        assert verificar_ots(invalida, DIGEST, referencia)["reason"] == "invalid_proof"
    assert verificar_ots(prueba, DIGEST, {358392: (hash_fijado, raiz)})["status"] == "unverifiable"
    assert verificar_ots(prueba, DIGEST, {358391: (hash_fijado, raiz[::-1])})["status"] == "unverifiable"


def test_referencia_rechaza_hash_fijado_incorrecto(tmp_path):
    filas = json.loads(REFERENCIA.read_text(encoding="utf-8"))
    filas[0]["hash"] = "00" * 32
    ref = tmp_path / "referencia.json"
    ref.write_text(json.dumps(filas), encoding="utf-8")
    with pytest.raises(ValueError, match="distinta del hash fijado"):
        cargar_referencia(ref)


def test_combina_ramas_de_recibos_y_conserva_las_atestaciones():
    prueba = RECIBO.read_bytes()
    digest = bytes.fromhex(DIGEST)
    ramas = prueba[len(MAGIC) + 2 + len(digest):]
    combinada = construir_ots(digest, [b"\xff" + RESP_A + ramas, RESP_A])
    assert verificar_ots(combinada, DIGEST, cargar_referencia(REFERENCIA))["status"] == "verified"


def test_recibo_pendiente_ilegible_queda_sin_verificar():
    prueba = construir_ots(bytes.fromhex(DIGEST), [RESP_A.replace(b"cal-a", b"cal@a")])
    assert verificar_ots(prueba, DIGEST)["reason"] == "invalid_proof"


@pytest.mark.asyncio
async def test_api_distingue_pendiente_sin_referencia_y_verificado(tmp_path):
    ruta = tmp_path / "referencia.json"
    app = make_app(tmp_path, mining_difficulty=1, anchor_interval=1,
                   anchor_role="never", bitcoin_reference_file=str(ruta))
    bc = app.state.node.blockchain
    assert mine_and_add(bc)[0]
    bloque = bc.chain[1]
    digest = bytes.fromhex(bloque.hash)
    # Cabecera sintética para esta cadena temporal. La prueba anterior usa Bitcoin real.
    sufijo = b"\x11" * 32
    raiz = hashlib.sha256(hashlib.sha256(digest + sufijo).digest()).digest()
    cabecera = b"\x01" + b"\x00" * 35 + raiz + b"\x00" * 12
    hash_bitcoin = hashlib.sha256(hashlib.sha256(cabecera).digest()).digest()[::-1].hex()
    bc.store.put_anchor(1, bloque.hash, CAL_A, 0, RESP_A, "pending")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://127.0.0.1") as cliente:
        assert (await cliente.get("/anchors/1/bitcoin")).json() == {
            "status": "pending", "block_hash": bloque.hash,
        }
        prueba = b"\xf0\x20" + sufijo + b"\x08\x08\x00" + TAG_BITCOIN + b"\x01\x2a"
        bc.store.put_anchor(1, bloque.hash, CAL_A, 0, prueba, "upgraded")
        assert (await cliente.get("/anchors/1/bitcoin")).json()["status"] == "unverifiable"
        ruta.write_text(json.dumps([{"height": 42, "hash": hash_bitcoin,
                                     "header": cabecera.hex()}]), encoding="utf-8")
        assert (await cliente.get("/anchors/1/bitcoin")).json() == {
            "status": "verified", "height": 42, "hash": hash_bitcoin, "block_hash": bloque.hash,
        }
        assert (await cliente.get("/anchors/1.ots")).content == construir_ots(digest, [prueba])
        assert (await cliente.get("/anchors/2/bitcoin")).status_code == 404
