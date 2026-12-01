"""La exportación JSON preserva los respaldos SQLite ya creados desde la CLI."""
import json
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from blockchain.core.chain import Blockchain
from tests.helpers import mine_and_add


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "exportar_cadena.py"


def ejecutar(origen, *argumentos):
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(origen), *argumentos],
        cwd=origen.parent, capture_output=True, timeout=30,
    )


def test_exportacion_json_conserva_respaldo_sqlite_restaurable(tmp_path):
    origen = tmp_path / "origen"
    respaldo = tmp_path / "copia"
    with closing(Blockchain("prueba", str(origen), initial_difficulty=1)) as cadena:
        assert mine_and_add(cadena)[0]
        punta = cadena.last_block.hash

    creado = ejecutar(origen, "--respaldo-sqlite", respaldo)
    assert creado.returncode == 0, creado.stderr
    original = respaldo.read_bytes()
    rechazado = ejecutar(origen, "-o", respaldo)
    assert rechazado.returncode != 0
    assert respaldo.read_bytes() == original

    restaurada = tmp_path / "restaurada"
    restaurada.mkdir()
    shutil.copyfile(respaldo, restaurada / "chain.db")
    with closing(Blockchain("prueba", str(restaurada), initial_difficulty=1,
                            revalidate_on_start="full")) as cadena:
        assert cadena.replayed_on_start == 1
        assert cadena.last_block.hash == punta


def test_exportacion_json_actualiza_una_exportacion_previa(tmp_path):
    origen = tmp_path / "origen"
    salida = tmp_path / "bloques.json"
    with closing(Blockchain("prueba", str(origen), initial_difficulty=1)) as cadena:
        inicial = ejecutar(origen, "-o", salida)
        assert inicial.returncode == 0, inicial.stderr
        assert len(json.loads(salida.read_text(encoding="utf-8"))) == 1
        assert mine_and_add(cadena)[0]
        esperado = [bloque.to_dict() for bloque in cadena.chain]
    actualizado = ejecutar(origen, "-o", salida)
    assert actualizado.returncode == 0, actualizado.stderr
    assert json.loads(salida.read_text(encoding="utf-8")) == esperado
