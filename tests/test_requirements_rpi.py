"""Regresiones de selección de dependencias en el instalador de Raspberry Pi."""

import shutil
import subprocess
from pathlib import Path

import pytest


RAIZ = Path(__file__).resolve().parents[1]
LOCK = "requirements/rpi-bookworm-arm64-py311.txt"
DETENER_TRAS_PIP = 73

ENTORNO_SIMULADO = r"""
export UPB_DIR="$PWD" SKIP_APT=1 UPB_USER=prueba
export CODENAME_PRUEBA="$1" ARQUITECTURA_PRUEBA="$2" PYTHON_PRUEBA="$3"

# Solo se ejecutan comandos de Bash y el Python simulado del entorno virtual.
PATH="$PWD/sin-comandos"
mkdir() { test -d "${@: -1}"; }
dpkg() { printf '%s\n' "$ARQUITECTURA_PRUEBA"; }
function [ {
    if test "$1" = -r && test "$2" = /etc/os-release; then
        return 0
    fi
    builtin [ "$@"
}
function . {
    if test "$1" = /etc/os-release; then
        VERSION_CODENAME="$CODENAME_PRUEBA"
    else
        builtin . "$@"
    fi
}
pip() { venv/bin/python -m pip "$@"; }

builtin . ./setup_rpi.sh
"""

PYTHON_SIMULADO = r"""#!/bin/bash
if [ "$1" = -c ]; then
    [ "$PYTHON_PRUEBA" = 3.11 ]
    exit $?
fi
if [ "$1" = -m ] && [ "$2" = pip ]; then
    shift 2
    printf '%s\n' "$*" >> comandos.log
    for argumento in "$@"; do
        if [ "$argumento" = -r ]; then
            exit 73
        fi
    done
    exit 0
fi
exit 82
"""


@pytest.mark.parametrize(
    ("version_so", "arquitectura", "python", "usa_lock"),
    [
        ("bookworm", "arm64", "3.11", True),
        ("bookworm", "armhf", "3.11", False),
        ("bookworm", "arm64", "3.12", False),
        ("trixie", "arm64", "3.11", False),
    ],
)
def test_setup_rpi_selecciona_dependencias(tmp_path, version_so, arquitectura, python, usa_lock):
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("sin bash")

    shutil.copyfile(RAIZ / "scripts" / "setup_rpi.sh", tmp_path / "setup_rpi.sh")
    ejecutable = tmp_path / "venv" / "bin" / "python"
    ejecutable.parent.mkdir(parents=True)
    ejecutable.write_text(PYTHON_SIMULADO, encoding="utf-8", newline="\n")
    ejecutable.chmod(0o755)
    (ejecutable.parent / "activate").touch()

    resultado = subprocess.run(
        [bash, "-c", ENTORNO_SIMULADO, "prueba", version_so, arquitectura, python],
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )

    assert resultado.returncode == DETENER_TRAS_PIP, resultado.stdout + resultado.stderr
    comandos = (tmp_path / "comandos.log").read_text(encoding="utf-8").splitlines()
    if usa_lock:
        assert len(comandos) == 1
        instalacion = comandos[0].split()
        assert instalacion[0] == "install"
        assert "--require-hashes" in instalacion
        assert "--only-binary=:all:" in instalacion
        assert instalacion[instalacion.index("-r") + 1] == LOCK
    else:
        assert comandos[-1].split()[:3] == ["install", "-r", "requirements.txt"]
