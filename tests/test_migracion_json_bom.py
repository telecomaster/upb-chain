"""Recuperación de historiales JSON con marca de orden de bytes."""
import json
from codecs import BOM_UTF16_BE, BOM_UTF16_LE
from contextlib import closing

import pytest

from blockchain.core.chain import Blockchain
from blockchain.core.transaction import Transaction, TransactionType
from blockchain.core.wallet import Wallet
from tests.helpers import mine_and_add


@pytest.mark.parametrize("principal_truncado", [False, True], ids=["principal", "respaldo"])
def test_migracion_json_con_bom(tmp_path, principal_truncado):
    with closing(Blockchain("prueba", str(tmp_path / "origen"), initial_difficulty=1)) as cadena:
        assert mine_and_add(cadena)[0]
        anterior = json.dumps([b.to_dict() for b in cadena.chain])
        punta_anterior = cadena.last_block.hash
        assert mine_and_add(cadena)[0]
        actual = json.dumps([b.to_dict() for b in cadena.chain])
        punta_actual = cadena.last_block.hash

    destino = tmp_path / "restaurar"
    destino.mkdir()
    if principal_truncado:
        principal, respaldo = b"[{", anterior.encode("utf-8-sig")
        punta_esperada = punta_anterior
    else:
        principal, respaldo = actual.encode("utf-8-sig"), anterior.encode("utf-8")
        punta_esperada = punta_actual
    (destino / "chain.json").write_bytes(principal)
    (destino / "chain.json.bak").write_bytes(respaldo)

    with closing(Blockchain("prueba", str(destino), initial_difficulty=1)) as migrada:
        assert migrada.last_block.hash == punta_esperada
    assert (destino / "chain.json.migrated").read_bytes() == principal
    assert (destino / "chain.json.bak.migrated").read_bytes() == respaldo
    with closing(Blockchain("prueba", str(destino), initial_difficulty=1,
                            revalidate_on_start="full")) as reabierta:
        assert reabierta.last_block.hash == punta_esperada


@pytest.fixture
def historial_unicode(tmp_path):
    titular = Wallet.generate()
    dato = "Verificación de Muñoz 漢"
    tx = Transaction(type=TransactionType.DATA_RECORD, sender=titular.address,
                     recipient="DEST", payload={"texto": dato}, nonce=1)
    tx.sign(titular.private_key_hex)
    with closing(Blockchain("prueba", str(tmp_path / "origen"), initial_difficulty=1)) as cadena:
        assert mine_and_add(cadena, [tx])[0]
        texto = json.dumps([b.to_dict() for b in cadena.chain], ensure_ascii=False)
        return texto, dato, cadena.last_block.hash


@pytest.mark.parametrize(("nombre", "marca", "codificacion"), [
    ("chain.json", BOM_UTF16_LE, "utf-16-le"),
    ("chain.json.bak", BOM_UTF16_BE, "utf-16-be"),
])
def test_restaura_historial_utf16_con_marca(tmp_path, historial_unicode, nombre, marca, codificacion):
    texto, dato, punta = historial_unicode
    original = marca + texto.encode(codificacion)
    (tmp_path / nombre).write_bytes(original)
    for _ in range(2):
        with closing(Blockchain("prueba", str(tmp_path), initial_difficulty=1,
                                revalidate_on_start="full")) as cadena:
            assert cadena.last_block.hash == punta
            assert cadena.last_block.transactions[0]["payload"] == {"texto": dato}
    assert (tmp_path / (nombre + ".migrated")).read_bytes() == original


def test_historial_utf16_con_texto_alterado_no_se_archiva(tmp_path, historial_unicode):
    texto, dato, _ = historial_unicode
    original = BOM_UTF16_LE + texto.replace(dato, "otro nombre").encode("utf-16-le")
    archivo = tmp_path / "chain.json"
    archivo.write_bytes(original)
    with pytest.raises(ValueError, match="cadena inválida"):
        with closing(Blockchain("prueba", str(tmp_path), initial_difficulty=1)):
            pass
    assert archivo.read_bytes() == original
    assert not (tmp_path / "chain.json.migrated").exists()
