"""Copia SVG publicados entre réplicas de una misma red."""

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
from tempfile import NamedTemporaryFile


NOMBRE_SVG = re.compile(r"[0-9a-f]{64}\.svg")
FILTRO_RSYNC = "/" + "[0-9a-f]" * 64 + ".svg"


def publicar_copia(origen, directorio):
    """Publica un archivo completo mediante un enlace exclusivo en el destino."""
    destino = directorio / origen.name
    if destino.is_symlink():
        raise ValueError(f"Enlace inesperado en {destino}")
    if destino.is_file() and destino.read_bytes() == origen.read_bytes():
        return

    temporal = NamedTemporaryFile(dir=directorio, delete=False)
    nombre = Path(temporal.name)
    try:
        with temporal:
            with origen.open("rb") as entrada:
                shutil.copyfileobj(entrada, temporal)
            temporal.flush()
            os.fsync(temporal.fileno())
        try:
            os.link(nombre, destino)
        except FileExistsError:
            if (
                destino.is_symlink()
                or not destino.is_file()
                or destino.read_bytes() != nombre.read_bytes()
            ):
                raise ValueError(f"Conflicto de SVG inmutable en {destino}") from None
    finally:
        nombre.unlink()


def copiar(origen, destinos):
    directorios = [Path(destino) / "openbadges" for destino in destinos]
    for directorio in directorios:
        directorio.mkdir(exist_ok=True)

    errores = []
    for archivo in sorted(origen.iterdir()):
        if not NOMBRE_SVG.fullmatch(archivo.name) or not stat.S_ISREG(archivo.lstat().st_mode):
            continue
        for directorio in directorios:
            try:
                publicar_copia(archivo, directorio)
            except (ValueError, OSError) as exc:
                errores.append(str(exc))
    if errores:
        raise ValueError("\n".join(errores))


def replicar(config):
    destinos = config["destinos"]
    if "origen" in config:
        copiar(Path(config["origen"]) / "openbadges", destinos)
        return

    ssh = shlex.join(["ssh", "-F", config["config_ssh"], "-o", "BatchMode=yes",
                      "-o", "StrictHostKeyChecking=yes"])
    cache = Path(config.get("cache") or os.environ["STATE_DIRECTORY"])
    cache.mkdir(mode=0o700, exist_ok=True)
    subprocess.run([
        "rsync", "--recursive", "--times", "--timeout=10", "--rsh", ssh,
        "--include", FILTRO_RSYNC, "--exclude", "*", "--",
        config["remoto"], str(cache) + "/",
    ], check=True, timeout=30)
    copiar(cache, destinos)


if __name__ == "__main__":
    try:
        with open(sys.argv[1], encoding="utf-8") as archivo_config:
            replicar(json.load(archivo_config))
    except (IndexError, KeyError, ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"No se pudo completar la réplica de Open Badges: {exc}")
