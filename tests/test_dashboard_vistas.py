"""Renderizado de la tabla de bloques, el QR y las simulaciones del dashboard."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="node no está instalado")
def test_vistas_del_panel_renderizan_las_respuestas_como_texto():
    prueba = Path(__file__).parent / "js" / "dashboard_vistas.mjs"
    subprocess.run([shutil.which("node"), str(prueba)], check=True, timeout=30)


@pytest.mark.skipif(shutil.which("node") is None, reason="node no está instalado")
def test_panel_coordina_el_sondeo_la_lectura_y_la_exportacion_de_analitica():
    prueba = Path(__file__).parent / "js" / "dashboard_analitica.mjs"
    subprocess.run([shutil.which("node"), str(prueba)], check=True, timeout=30)
