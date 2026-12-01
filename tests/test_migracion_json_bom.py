"""Recuperación de historiales JSON guardados con la marca UTF-8 de Windows."""
import json
from contextlib import closing

import pytest

from blockchain.core.chain import Blockchain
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
