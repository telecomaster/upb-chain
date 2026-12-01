"""
Exporta los bloques a JSON o crea un respaldo completo de SQLite (P2-4).

Desde P2-4 el nodo guarda la cadena en SQLite (``<DATA_DIR>/chain.db``). Este
script deja la cadena como la lista de bloques de antes (``Block.to_dict()``),
útil para inspeccionarla en clase, compararla entre nodos o abrirla en un editor.
Abre la base en modo solo lectura: se puede usar con el nodo encendido. La
salida tampoco puede sobrescribir los originales archivados al migrar desde JSON.

Uso (desde la raíz del repo):
    venv\\Scripts\\python.exe scripts\\exportar_cadena.py [DATA_DIR] [-o salida.json]

Con ``--respaldo-sqlite DESTINO`` se crea una copia nueva de la base completa,
incluso con el nodo encendido. Para restaurarla, copie el respaldo como
``chain.db`` en un DATA_DIR vacío y arranque con la misma configuración de red
y réplicas. La validación completa se activa con REVALIDATE_ON_START=full.

Sin DATA_DIR se usa el de la configuración (.env / variables de entorno). Sin
``-o`` se escribe ``<DATA_DIR>/chain_export.json``. Con ``-o -`` se imprime; la salida redirigida usa UTF-8.

La exportación JSON contiene solo bloques. En PoW puede importarse como
``chain.json`` en un DATA_DIR vacío. La restauración de PBFT necesita el
respaldo SQLite, que incluye los certificados de commit. En una salida con varios enlaces
físicos, la CLI actualiza el mismo inodo. Si falla también su restauración, el mensaje indica
dónde quedó la copia completa de la exportación anterior.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from blockchain.core.block import GENESIS_HASH  # noqa: E402
from blockchain.core.storage import ChainStore, SCHEMA_VERSION, StorageError  # noqa: E402


def exportar(data_dir: Path) -> list:
    """Bloques de ``<data_dir>/chain.db`` en orden de altura (lista de dicts)."""
    store = ChainStore(Path(data_dir) / "chain.db", readonly=True)
    try:
        return store.load_blocks()
    finally:
        store.close()


def respaldar_sqlite(data_dir: Path, destino: Path) -> None:
    """Publica una copia SQLite consistente con un nombre nuevo."""
    origen = data_dir / "chain.db"
    if _es_archivo_sqlite(destino, origen) or os.path.lexists(destino):
        raise StorageError("el respaldo requiere un destino nuevo fuera de los archivos de SQLite")
    uri = origen.resolve().as_uri() + "?mode=ro"
    # Copiar en el mismo volumen permite publicar el archivo completo de forma atómica.
    with TemporaryDirectory(dir=destino.parent) as carpeta:
        copia = Path(carpeta) / "chain.db"
        with closing(sqlite3.connect(uri, uri=True)) as lectura, closing(sqlite3.connect(copia)) as escritura:
            lectura.backup(escritura, pages=256)
            version = escritura.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            genesis = escritura.execute("SELECT hash FROM blocks WHERE height=0").fetchone()
            if version != (str(SCHEMA_VERSION),) or genesis != (GENESIS_HASH,):
                raise StorageError("la base no contiene un historial UPB-Chain de esquema compatible")
            if escritura.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise StorageError("falló la comprobación de integridad del respaldo")
        # Un diario huérfano del mismo nombre podría aplicarse al abrir el respaldo.
        if any(os.path.lexists(str(destino) + sufijo) for sufijo in ("-wal", "-shm", "-journal")):
            raise StorageError("el destino tiene archivos auxiliares de SQLite")
        # Ambos mecanismos fallan si otro proceso creó el destino durante la copia.
        if os.name == "nt":
            os.rename(copia, destino)
        else:
            os.link(copia, destino)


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


def _reservar_salida(archivo) -> None:
    """Excluye otras exportaciones al mismo archivo hasta cerrar el descriptor."""
    if os.name == "nt":
        import msvcrt
        # Bloquear el byte siguiente a la firma permite leer los 16 primeros
        # desde otro descriptor. Windows admite bloquear más allá del final.
        archivo.seek(16)
        msvcrt.locking(archivo.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(archivo.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _copiar_a_salida(origen, destino) -> None:
    """El descriptor sin búfer puede aceptar solo una parte cuando se agota el espacio."""
    while bloque := origen.read(64 * 1024):
        restante = memoryview(bloque)
        while restante:
            escritos = destino.write(restante)
            if not escritos:
                raise OSError("escritura incompleta de la exportación")
            restante = restante[escritos:]


def _actualizar_enlaces(archivo, temporal: Path, longitud: int) -> None:
    """Mantiene el inodo compartido. Reserva el crecimiento antes de tocar los bytes previos."""
    respaldo = NamedTemporaryFile(prefix=".upb-anterior-", dir=temporal.parent.parent, delete=False)
    anterior = Path(respaldo.name)
    conservar_respaldo = False
    try:
        with respaldo:
            archivo.seek(0)
            shutil.copyfileobj(archivo, respaldo)
            respaldo.flush()
            os.fsync(respaldo.fileno())

        prefijo_modificado = False
        try:
            with temporal.open("rb") as nuevo:
                archivo.seek(longitud)
                nuevo.seek(longitud)
                _copiar_a_salida(nuevo, archivo)
                os.fsync(archivo.fileno())
                nuevo.seek(0)
                archivo.seek(0)
                prefijo_modificado = True
                _copiar_a_salida(nuevo, archivo)
                archivo.truncate()
                os.fsync(archivo.fileno())
        except OSError:
            # Libera el espacio reservado por el candidato antes de recuperar el inodo.
            try:
                temporal.unlink()
            except OSError:
                pass  # Se intenta restaurar también si no se pudo liberar ese espacio.
            try:
                archivo.truncate(longitud)
                if prefijo_modificado:
                    archivo.seek(0)
                    with anterior.open("rb") as copia:
                        _copiar_a_salida(copia, archivo)
                os.fsync(archivo.fileno())
                if os.fstat(archivo.fileno()).st_size != longitud:
                    raise OSError("longitud inesperada al restaurar la exportación")
            except OSError as error:
                conservar_respaldo = True
                raise OSError(f"No se pudo restaurar el archivo; copia anterior en {anterior}") from error
            raise
    finally:
        if not conservar_respaldo:
            anterior.unlink(missing_ok=True)


def _reemplazar(archivo, destino: Path, nuevo: Path) -> None:
    """Publica el candidato conservando los permisos del archivo que reemplaza."""
    if os.name == "nt":
        from ctypes import WinDLL, WinError, get_last_error
        from uuid import uuid4
        # ReplaceFileW conserva DACL y flujos NTFS. Una copia con nombre permite
        # recuperar el original si Windows logra moverlo pero no publicar el nuevo.
        anterior = destino.with_name(f".upb-anterior-{uuid4().hex}")
        archivo.close()
        reemplazar = WinDLL("kernel32", use_last_error=True).ReplaceFileW
        if not reemplazar(str(destino), str(nuevo), str(anterior), 0, None, None):
            error = WinError(get_last_error())
            if anterior.exists() and not destino.exists():
                try:
                    anterior.rename(destino)
                except OSError as fallo:
                    raise OSError(f"No se pudo restaurar el archivo; copia anterior en {anterior}") from fallo
            raise error
        anterior.unlink()
        return

    original, candidato = os.fstat(archivo.fileno()), nuevo.stat()
    if (original.st_uid, original.st_gid) != (candidato.st_uid, candidato.st_gid):
        os.chown(nuevo, original.st_uid, original.st_gid)
    shutil.copystat(destino, nuevo)
    os.utime(nuevo, ns=(candidato.st_atime_ns, candidato.st_mtime_ns))
    nuevo.replace(destino)


def _publicar_json(salida: Path, texto: str) -> None:
    destino = salida.resolve()
    if destino.exists() and not destino.is_file():
        with open(destino, "a", encoding="utf-8") as flujo:
            flujo.write(texto)
        return

    with ExitStack() as pila:
        if os.name == "nt":
            # Windows exige cerrar el destino para reemplazarlo. O_EXCL reserva el nombre
            # durante ese intervalo y O_TEMPORARY lo libera incluso si el proceso termina.
            nombre = hashlib.sha256(os.fsencode(os.path.normcase(destino.name))).hexdigest()
            reserva = destino.with_name(f".upb-export-{nombre}.lock")
            fd = os.open(reserva, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_TEMPORARY, 0o600)
            pila.callback(os.close, fd)
        archivo = pila.enter_context(open(
            destino, "r+b", buffering=0, opener=lambda ruta, flags: os.open(ruta, flags | os.O_CREAT, 0o666),
        ))
        _reservar_salida(archivo)
        original = os.fstat(archivo.fileno())
        if not os.path.samestat(original, destino.stat()):
            raise OSError("el destino de exportación cambió durante la apertura")
        archivo.seek(0)
        if archivo.read(16) == b"SQLite format 3\x00":
            raise OSError("el destino de exportación contiene una base SQLite")

        with TemporaryDirectory(dir=destino.parent) as carpeta:
            temporal = Path(carpeta) / "nuevo.json"
            with open(temporal, "w", encoding="utf-8") as nuevo:
                nuevo.write(texto)
                nuevo.flush()
                os.fsync(nuevo.fileno())
            if not os.path.samestat(original, destino.stat()):
                raise OSError("el destino de exportación cambió durante la escritura")
            if os.fstat(archivo.fileno()).st_nlink > 1:
                _actualizar_enlaces(archivo, temporal, original.st_size)
            else:
                _reemplazar(archivo, destino, temporal)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Exporta bloques a JSON o crea un respaldo SQLite restaurable (P2-4).")
    parser.add_argument("data_dir", nargs="?", help="directorio de datos del nodo")
    formato = parser.add_mutually_exclusive_group()
    formato.add_argument("--respaldo-sqlite", type=Path, metavar="DESTINO",
                         help="crea un archivo SQLite nuevo con bloques, estado y certificados PBFT")
    formato.add_argument("-o", "--salida", help="archivo de salida ('-' = pantalla)")
    args = parser.parse_args(argv)
    if args.data_dir:
        data_dir = Path(args.data_dir)
    else:
        from config import load_settings
        data_dir = Path(load_settings().data_dir)
    if args.respaldo_sqlite is not None:
        try:
            respaldar_sqlite(data_dir, args.respaldo_sqlite)
        except (OSError, sqlite3.Error, StorageError) as e:
            parser.exit(1, f"No se pudo crear el respaldo: {e}\n")
        print("Respaldo SQLite creado.")
        return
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
    try:
        _publicar_json(salida, texto)
    except OSError as e:
        parser.exit(1, f"No se pudo escribir la exportación: {e}\n")
    # Una consola con alfabeto limitado puede representar parte de la ruta con escapes.
    codificacion = sys.stdout.encoding or "utf-8"
    ruta_visible = str(salida).encode(codificacion, errors="backslashreplace").decode(codificacion)
    print(f"{len(bloques)} bloques exportados a {ruta_visible}")


if __name__ == "__main__":
    main()
