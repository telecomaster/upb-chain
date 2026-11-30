"""Aceptación del arnés de confirmación por su entrada de línea de comandos."""

import json
import math
import os
from pathlib import Path
import subprocess
import sys

import pytest


RAIZ = Path(__file__).resolve().parents[1]
SCRIPT = RAIZ / "scripts" / "experiments" / "latencia_confirmacion.py"


def _ejecutar(*opciones, cwd=RAIZ, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *opciones],
        cwd=cwd,
        env={**(os.environ if env is None else env), "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        timeout=45,
    )


def test_cli_confirma_la_misma_carga_con_y_sin_analitica(tmp_path):
    datos_entorno = tmp_path / "datos-entorno"
    datos_dotenv = tmp_path / "datos-dotenv"
    dotenv = tmp_path / ".env"
    configuracion = f'DATA_DIR="{datos_dotenv.as_posix()}"\nMINING_DIFFICULTY=invalida\n'
    dotenv.write_text(configuracion, encoding="utf-8")
    entorno = {
        **os.environ,
        "DATA_DIR": str(datos_entorno),
        "CONSENSUS": "invalido",
        "PEERS": "127.0.0.1:0",
    }

    resultado = _ejecutar("--bloques", "2", "--tx-por-bloque", "2", cwd=tmp_path, env=entorno)

    assert resultado.returncode == 0, resultado.stderr
    assert not datos_entorno.exists()
    assert not datos_dotenv.exists()
    assert dotenv.read_text(encoding="utf-8") == configuracion
    informe = json.loads(resultado.stdout)
    for nombre in ("sin_analitica", "con_analitica"):
        fase = informe[nombre]
        assert fase["confirmadas"] == 4
        mediana = fase["latencia_ms"]["mediana"]
        p95 = fase["latencia_ms"]["p95"]
        assert math.isfinite(mediana) and math.isfinite(p95)
        assert 0 <= mediana <= p95

    assert sum(informe["sin_analitica"]["consultas_analitica"].values()) == 0
    consultas = informe["con_analitica"]["consultas_analitica"]
    assert set(consultas) <= {"200", "503"}
    assert sum(consultas.values()) == 2 * informe["parametros"]["consultas_analitica_por_bloque"]
    assert consultas.get("200", 0) >= 2


@pytest.mark.parametrize(
    ("bloques", "tx_por_bloque"),
    [(0, 2), (33, 2), (2, 0), (2, 33), (32, 5)],
)
def test_cli_rechaza_carga_fuera_de_los_limites(bloques, tx_por_bloque):
    resultado = _ejecutar("--bloques", str(bloques), "--tx-por-bloque", str(tx_por_bloque))

    assert resultado.returncode == 2, resultado.stderr
    assert not resultado.stdout
    assert "--bloques" in resultado.stderr
    assert "--tx-por-bloque" in resultado.stderr
