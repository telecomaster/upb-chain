"""La exportación JSON preserva los respaldos SQLite ya creados desde la CLI."""
import json
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from blockchain.core.chain import Blockchain
from scripts import exportar_cadena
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


def test_exportaciones_solapadas_por_enlace_conservan_un_solo_json(tmp_path, monkeypatch):
    origen = tmp_path / "origen"
    salida = tmp_path / "bloques.json"
    with closing(Blockchain("prueba", str(origen))) as cadena:
        esperado = [b.to_dict() for b in cadena.chain]
    salida.write_text("[]", encoding="utf-8")
    alias = tmp_path / "otra-ruta.json"
    alias.hardlink_to(salida)
    competidora = []

    def abrir_con_otra_exportacion(ruta, modo, **opciones):
        archivo = open(ruta, modo, **opciones)
        if ruta == salida and modo == "a":
            escribir = archivo.write

            def intercalar(texto):
                competidora.append(ejecutar(origen, "-o", alias))
                return escribir(texto)

            archivo.write = intercalar
        return archivo

    monkeypatch.setattr(exportar_cadena, "open", abrir_con_otra_exportacion, raising=False)
    exportar_cadena.main([str(origen), "-o", str(salida)])
    assert len(competidora) == 1 and competidora[0].returncode != 0
    assert json.loads(alias.read_text(encoding="utf-8")) == esperado
    assert alias.samefile(salida)
    assert ejecutar(origen, "-o", alias).returncode == 0
