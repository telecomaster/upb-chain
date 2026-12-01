"""El respaldo de un nodo PBFT abierto se restaura sin perder escrituras del WAL."""
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from blockchain.consensus.pbft import ReplicaSet
from blockchain.core.chain import Blockchain
from blockchain.core.wallet import Wallet
from scripts.ensayar_recuperacion import emitir, estado


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "exportar_cadena.py"


def test_respaldo_sqlite_en_caliente_restaura_estado_y_certificados(tmp_path):
    autoridad, titular = Wallet.generate(), Wallet.generate().address
    firmantes = {f"r{i}": Wallet.generate() for i in range(4)}
    replicas = ReplicaSet.from_list([
        {"id": rid, "public_key": llave.public_key_hex, "address": "localhost:1"}
        for rid, llave in firmantes.items()
    ])
    opciones = dict(consensus="pbft", replica_set=replicas, snapshot_interval=1,
                    authority_address=autoridad.address, revalidate_on_start="full")
    origen = tmp_path / "origen"
    copia = tmp_path / "restaurada" / "chain.db"
    copia.parent.mkdir()
    cli = [sys.executable, str(SCRIPT), str(origen), "--respaldo-sqlite", str(copia)]
    with closing(Blockchain("prueba", str(origen), **opciones)) as activa:
        base = origen / "chain.db"
        with closing(sqlite3.connect(base)) as control:
            assert control.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() == (0, 0, 0)
        anterior = base.read_bytes()
        emitir(activa, autoridad, titular, firmantes)
        esperado = estado(activa, autoridad.address, titular, 1)
        # El bloque certificado está confirmado pero todavía no está en el archivo principal.
        assert base.read_bytes() == anterior
        wal = origen / "chain.db-wal"
        pendiente_de_checkpoint = wal.read_bytes()
        assert pendiente_de_checkpoint

        resultado = subprocess.run(cli, cwd=tmp_path, capture_output=True, timeout=30)
        assert resultado.returncode == 0, resultado.stderr
        assert base.read_bytes() == anterior and wal.read_bytes() == pendiente_de_checkpoint

        # Un segundo respaldo debe respetar la copia aunque la cadena ya haya avanzado.
        bytes_copia = copia.read_bytes()
        emitir(activa, autoridad, titular, firmantes)
        repetido = subprocess.run(cli, cwd=tmp_path, capture_output=True, timeout=30)
        assert repetido.returncode != 0
        assert copia.read_bytes() == bytes_copia
        estado(activa, autoridad.address, titular, 2)

    with closing(Blockchain("prueba", str(copia.parent), **opciones)) as restaurada:
        assert restaurada.replayed_on_start == 1
        assert estado(restaurada, autoridad.address, titular, 1) == esperado


@pytest.mark.parametrize("sufijo", ["-wal", "-shm", "-journal"])
def test_respaldo_rechaza_auxiliar_huerfano_del_destino(tmp_path, sufijo):
    origen = tmp_path / "origen"
    destino = tmp_path / "copia.db"
    auxiliar = destino.with_name(destino.name + sufijo)
    auxiliar.write_bytes(b"contenido previo")
    with closing(Blockchain("prueba", str(origen))):
        resultado = subprocess.run(
            [sys.executable, str(SCRIPT), str(origen), "--respaldo-sqlite", str(destino)],
            cwd=tmp_path, capture_output=True, timeout=30,
        )
    assert resultado.returncode != 0
    assert b"auxiliares" in resultado.stderr
    assert not destino.exists()
    assert auxiliar.read_bytes() == b"contenido previo"
