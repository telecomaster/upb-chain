"""Aceptación del ensayo desde un directorio ajeno al repositorio."""
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ensayar_recuperacion.py"


def test_cli_ensaya_en_copias_descartables(tmp_path):
    datos = tmp_path / "datos_del_nodo"
    datos.mkdir()
    legado = datos / "chain.json"
    centinela = b'{"centinela": true}'
    legado.write_bytes(centinela)
    temporales = tmp_path / "temporales"
    temporales.mkdir()
    entorno = os.environ.copy()
    entorno.update(
        DATA_DIR=str(datos),
        TMPDIR=str(temporales),
        TEMP=str(temporales),
        TMP=str(temporales),
        PYTHONIOENCODING="utf-8",
    )

    resultado = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=tmp_path,
        env=entorno,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )

    assert resultado.returncode == 0, resultado.stderr
    for etapa in ("migración", "restauración", "reversión"):
        assert etapa in resultado.stdout.lower()
    assert legado.read_bytes() == centinela
    assert list(datos.iterdir()) == [legado]
    assert list(temporales.iterdir()) == []
    assert set(tmp_path.iterdir()) == {datos, temporales}


def test_historial_certificado_persistido_tras_revertir(tmp_path):
    from scripts.ensayar_recuperacion import ensayar

    ensayar(tmp_path)

    def historial(directorio):
        archivo = tmp_path / directorio / "chain.db"
        with closing(sqlite3.connect(archivo.as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute(
                "SELECT b.height, b.hash, c.block_hash, c.data FROM blocks b "
                "LEFT JOIN certificates c ON c.height = b.height "
                "WHERE b.height > 0 ORDER BY b.height"
            ).fetchall()

    previo = historial("respaldo-anterior")
    avanzado = historial("restauracion")
    revertido = historial("actualizacion")
    assert [fila[0] for fila in avanzado] == [1, 2, 3, 4]
    assert all(punta == hash_certificado and votos for _, punta, hash_certificado, votos in avanzado)
    assert previo == avanzado[:3] == revertido
