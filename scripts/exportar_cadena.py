"""
Exporta la cadena de ``chain.db`` a un JSON legible (P2-4).

Desde P2-4 el nodo guarda la cadena en SQLite (``<DATA_DIR>/chain.db``). Este
script deja la cadena como la lista de bloques de antes (``Block.to_dict()``),
útil para inspeccionarla en clase, compararla entre nodos o abrirla en un editor.
Abre la base en modo solo lectura: se puede usar con el nodo encendido. La
salida tampoco puede sobrescribir los originales archivados al migrar desde JSON.

Uso (desde la raíz del repo):
    venv\\Scripts\\python.exe scripts\\exportar_cadena.py [DATA_DIR] [-o salida.json]

Sin DATA_DIR se usa el de la configuración (.env / variables de entorno). Sin
``-o`` se escribe ``<DATA_DIR>/chain_export.json``. Con ``-o -`` se imprime; la salida redirigida usa UTF-8.

Nota: renombrar la exportación a ``chain.json`` en un DATA_DIR SIN chain.db hace
que el nodo la importe (con validación completa) al arrancar.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from blockchain.core.storage import ChainStore, StorageError  # noqa: E402


def exportar(data_dir: Path) -> list:
    """Bloques de ``<data_dir>/chain.db`` en orden de altura (lista de dicts)."""
    store = ChainStore(Path(data_dir) / "chain.db", readonly=True)
    try:
        return store.load_blocks()
    finally:
        store.close()


def _es_archivo_sqlite(salida: Path, base: Path) -> bool:
    """Reconoce la base y sus auxiliares incluso por enlaces físicos o simbólicos."""
    destino = salida.resolve()
    base = base.resolve()
    for sufijo in ("", "-wal", "-shm", "-journal"):
        protegido = base.with_name(base.name + sufijo).resolve()
        if destino == protegido:
            return True
        try:
            if destino.samefile(protegido):
                return True
        except FileNotFoundError:
            # La salida o un auxiliar puede no existir todavía.
            continue
    return False


def _es_archivo_migrado(salida: Path, data_dir: Path) -> bool:
    """Reconoce los originales conservados por la migración, incluso por un enlace."""
    if not salida.exists():
        return False
    for archivo in data_dir.glob("chain.json*"):
        if re.fullmatch(r"chain\.json(?:\.bak)?\.migrated(?:\.[1-9][0-9]*)?", archivo.name):
            if archivo.exists() and salida.samefile(archivo):
                return True
    return False


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Exporta chain.db a JSON (P2-4).")
    parser.add_argument("data_dir", nargs="?", help="directorio de datos del nodo")
    parser.add_argument("-o", "--salida", help="archivo de salida ('-' = pantalla)")
    args = parser.parse_args(argv)
    if args.data_dir:
        data_dir = Path(args.data_dir)
    else:
        from config import load_settings
        data_dir = Path(load_settings().data_dir)
    salida = Path(args.salida) if args.salida else data_dir / "chain_export.json"
    if args.salida != "-" and _es_archivo_sqlite(salida, data_dir / "chain.db"):
        parser.error("el destino de exportación coincide con un archivo de SQLite")
    if args.salida != "-" and _es_archivo_migrado(salida, data_dir):
        parser.error("el destino de exportación coincide con un original de la migración")
    try:
        bloques = exportar(data_dir)
    except StorageError as e:
        sys.exit(str(e))
    texto = json.dumps(bloques, indent=2, ensure_ascii=False)
    if args.salida == "-":
        if not sys.stdout.isatty() and hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write((texto + "\n").encode("utf-8"))
        else:
            print(texto)
        return
    with open(salida, "w", encoding="utf-8") as f:
        f.write(texto)
    # Una consola con alfabeto limitado puede representar parte de la ruta con escapes.
    codificacion = sys.stdout.encoding or "utf-8"
    ruta_visible = str(salida).encode(codificacion, errors="backslashreplace").decode(codificacion)
    print(f"{len(bloques)} bloques exportados a {ruta_visible}")


if __name__ == "__main__":
    main()
