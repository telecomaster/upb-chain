"""La exportación JSON preserva los respaldos SQLite ya creados desde la CLI."""
import errno
import json
import os
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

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


@pytest.mark.parametrize("fallo", ["escritura", "sincronización"])
def test_fallo_al_actualizar_conserva_el_json_y_permite_reintentar(tmp_path, monkeypatch, fallo):
    origen, salida = tmp_path / "origen", tmp_path / "bloques.json"
    with closing(Blockchain("prueba", str(origen), initial_difficulty=1)) as cadena:
        assert ejecutar(origen, "-o", salida).returncode == 0
        anterior = salida.read_bytes()
        assert mine_and_add(cadena)[0]
        esperado = [bloque.to_dict() for bloque in cadena.chain]

    def sin_espacio(*args):
        raise OSError(errno.ENOSPC, "Sin espacio")

    def abrir(ruta, modo, **opciones):
        archivo = open(ruta, modo, **opciones)
        if modo in ("a", "w") and fallo == "escritura":
            escribir = archivo.write

            def escribir_parte(texto):
                escribir(texto[:40])
                archivo.flush()
                sin_espacio()

            archivo.write = escribir_parte
        return archivo

    with monkeypatch.context() as parche:
        parche.setattr(exportar_cadena, "open", abrir, raising=False)
        if fallo == "sincronización":
            parche.setattr(os, "fsync", sin_espacio)
        with pytest.raises(SystemExit) as error:
            exportar_cadena.main([str(origen), "-o", str(salida)])
        assert error.value.code != 0
    assert salida.read_bytes() == anterior
    assert set(tmp_path.iterdir()) == {origen, salida}
    assert ejecutar(origen, "-o", salida).returncode == 0
    assert json.loads(salida.read_bytes()) == esperado


def test_dos_enlaces_conservan_el_json_si_no_cabe_el_crecimiento(tmp_path, monkeypatch):
    origen, salida, alias = tmp_path / "origen", tmp_path / "bloques.json", tmp_path / "alias"
    with closing(Blockchain("prueba", str(origen), initial_difficulty=1)) as cadena:
        assert ejecutar(origen, "-o", salida).returncode == 0
        alias.hardlink_to(salida)
        anterior = salida.read_bytes()
        assert mine_and_add(cadena)[0]
        esperado = [bloque.to_dict() for bloque in cadena.chain]

    def abrir(ruta, modo, **opciones):
        archivo = open(ruta, modo, **opciones)
        if ruta == salida and modo == "r+b":
            escribir = archivo.write

            def sin_espacio(datos):
                escribir(datos[:12])
                raise OSError(errno.ENOSPC, "Sin espacio")

            archivo.write = sin_espacio
        return archivo

    with monkeypatch.context() as parche:
        parche.setattr(exportar_cadena, "open", abrir, raising=False)
        with pytest.raises(SystemExit) as error:
            exportar_cadena.main([str(origen), "-o", str(salida)])
        assert error.value.code != 0
    assert salida.read_bytes() == alias.read_bytes() == anterior
    assert alias.samefile(salida)
    assert set(tmp_path.iterdir()) == {origen, salida, alias}
    assert ejecutar(origen, "-o", alias).returncode == 0
    assert alias.samefile(salida) and json.loads(salida.read_bytes()) == esperado


def test_escrituras_cortas_en_dos_enlaces_publican_todos_los_bytes(tmp_path, monkeypatch):
    origen, salida, alias = tmp_path / "origen", tmp_path / "bloques.json", tmp_path / "alias"
    with closing(Blockchain("prueba", str(origen), initial_difficulty=1)) as cadena:
        assert ejecutar(origen, "-o", salida).returncode == 0
        assert mine_and_add(cadena)[0]
        esperado = [bloque.to_dict() for bloque in cadena.chain]
    alias.hardlink_to(salida)

    def abrir(ruta, modo, **opciones):
        archivo = open(ruta, modo, **opciones)
        if ruta == salida and modo == "r+b":
            escribir = archivo.write
            archivo.write = lambda datos: escribir(datos[:23])
        return archivo

    monkeypatch.setattr(exportar_cadena, "open", abrir, raising=False)
    exportar_cadena.main([str(origen), "-o", str(salida)])
    assert alias.samefile(salida)
    assert json.loads(alias.read_bytes()) == esperado


@pytest.mark.skipif(os.name != "nt", reason="los flujos con nombre pertenecen a NTFS")
def test_exportacion_conserva_el_flujo_ntfs_del_destino(tmp_path):
    origen, salida = tmp_path / "origen", tmp_path / "bloques.json"
    with closing(Blockchain("prueba", str(origen))):
        salida.write_text("[]", encoding="utf-8")
        metadatos = Path(str(salida) + ":procedencia")
        try:
            metadatos.write_bytes(b"exportacion de prueba")
        except OSError:
            pytest.skip("el volumen no admite flujos NTFS")
        assert ejecutar(origen, "-o", salida).returncode == 0
        assert metadatos.read_bytes() == b"exportacion de prueba"
        assert len(json.loads(salida.read_bytes())) == 1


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
        if ruta == salida and modo == "r+b":
            escribir = archivo.write

            def intercalar(texto):
                if not competidora:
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
