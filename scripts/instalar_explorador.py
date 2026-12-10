"""Instala los archivos systemd del explorador desde un commit explícito."""

import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile


UNIDAD = "upbchain-explorador.service"
ARCHIVOS = {
    "deploy/explorador_proxy.py": Path("usr/local/lib/upbchain/explorador_proxy.py"),
    f"deploy/{UNIDAD}": Path("etc/systemd/system") / UNIDAD,
}
MARCA_REVISION = Path("usr/local/lib/upbchain/explorador-revision")


def leer_revision(repo, revision):
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        raise ValueError("Indique el hash completo del commit en minúsculas.")
    repo = repo.resolve()
    git = ["git", "-c", f"safe.directory={repo.as_posix()}", "-C", str(repo)]
    if subprocess.check_output([*git, "cat-file", "-t", revision]).strip() != b"commit":
        raise ValueError("La revisión debe identificar un commit.")
    return {
        destino: subprocess.check_output([*git, "show", f"{revision}:{origen}"])
        for origen, destino in ARCHIVOS.items()
    }


def publicar(destino, contenido):
    if (
        not destino.is_symlink()
        and destino.is_file()
        and (os.name != "posix" or stat.S_IMODE(destino.stat().st_mode) == 0o644)
        and destino.read_bytes() == contenido
    ):
        return False

    with tempfile.NamedTemporaryFile(dir=destino.parent, delete=False) as archivo:
        temporal = Path(archivo.name)
        try:
            archivo.write(contenido)
            archivo.close()
            temporal.chmod(0o644)
            temporal.replace(destino)
        finally:
            temporal.unlink(missing_ok=True)
    return True


def instalar(archivos, raiz, revision):
    biblioteca = raiz / MARCA_REVISION.parent
    biblioteca.mkdir(parents=True, exist_ok=True)
    biblioteca.chmod(0o755)
    marca = raiz / MARCA_REVISION
    revision_instalada = f"{revision}\n".encode("ascii")
    cambios = [publicar(raiz / destino, contenido) for destino, contenido in archivos.items()]
    if any(cambios) or not marca.is_file() or marca.read_bytes() != revision_instalada:
        marca.unlink(missing_ok=True)
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "try-restart", UNIDAD], check=True)
    subprocess.run(["systemctl", "enable", "--now", UNIDAD], check=True)
    publicar(marca, revision_instalada)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", help="hash completo del commit que se quiere instalar")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        parser.exit(1, "Ejecute el instalador como root en la Raspberry Pi.\n")
    try:
        instalar(leer_revision(args.repo, args.revision), Path("/"), args.revision)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"No se completó la instalación del explorador. {error}\n")
    print(f"Explorador instalado desde {args.revision} en http://127.0.0.1:8180.")


if __name__ == "__main__":
    main()
