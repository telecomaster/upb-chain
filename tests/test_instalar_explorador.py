"""Prueba la instalación del explorador sin escribir en el sistema anfitrión."""

import os
import shutil
import stat
import subprocess

import pytest

from scripts import instalar_explorador as instalador


def test_lee_el_commit_sin_tomar_archivos_del_arbol_de_trabajo(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("Git no está instalado.")

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args]).strip()

    git("init", "-q")
    for origen in instalador.ARCHIVOS:
        archivo = tmp_path / origen
        archivo.parent.mkdir(exist_ok=True)
        archivo.write_bytes(b"version inicial")
    git("add", "deploy")
    git("-c", "user.email=prueba@example.invalid", "-c", "user.name=Prueba",
        "-c", "commit.gpgsign=false", "commit", "-qm", "Instala el explorador")
    revision = git("rev-parse", "HEAD").decode("ascii")
    (tmp_path / "deploy/explorador_proxy.py").write_bytes(b"cambio local")

    assert instalador.leer_revision(tmp_path, revision) == {
        destino: b"version inicial" for destino in instalador.ARCHIVOS.values()
    }
    with pytest.raises(ValueError, match="hash completo"):
        instalador.leer_revision(tmp_path, "HEAD")


def test_instala_reinstala_y_revierte_en_un_directorio_temporal(tmp_path, monkeypatch):
    comandos = []
    (tmp_path / "etc/systemd/system").mkdir(parents=True)

    def systemctl(args, *, check):
        assert check
        comandos.append(args)

    monkeypatch.setattr(instalador.subprocess, "run", systemctl)
    primera = dict.fromkeys(instalador.ARCHIVOS.values(), b"version inicial")
    segunda = dict.fromkeys(instalador.ARCHIVOS.values(), b"version nueva")
    inicial, nueva = "1" * 40, "2" * 40
    recarga = [
        ["systemctl", "daemon-reload"],
        ["systemctl", "try-restart", instalador.UNIDAD],
        ["systemctl", "enable", "--now", instalador.UNIDAD],
    ]
    for archivos, revision, esperados in [
        (primera, inicial, recarga),
        (primera, inicial, recarga[-1:]),
        (segunda, nueva, recarga),
        (primera, inicial, recarga),
    ]:
        comandos.clear()
        instalador.instalar(archivos, tmp_path, revision)
        assert comandos == esperados
        assert (tmp_path / instalador.MARCA_REVISION).read_text(encoding="ascii") == f"{revision}\n"
        for destino, contenido in archivos.items():
            archivo = tmp_path / destino
            assert archivo.read_bytes() == contenido
            if os.name == "posix":
                assert stat.S_IMODE(archivo.stat().st_mode) == 0o644
