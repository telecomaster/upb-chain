"""Anclaje público de la cabeza de la cadena con OpenTimestamps (idea 3).

NO es consenso: es un trabajo local y de mejor esfuerzo. Nunca bloquea ni altera la
validación; si los calendarios no responden, se registra el fallo y se reintenta luego.

Qué se sella: cada ``ANCHOR_INTERVAL`` bloques (alturas múltiplos del intervalo) se envía
a los calendarios el **hash del bloque como 32 bytes** (el hash ya es un SHA-256, así que
se usa tal cual como "hash del archivo" del formato OTS). No hay archivo original: para
verificar con el cliente oficial se pasa el digest directamente (ver docs/arquitectura.md).

Formato .ots escrito a mano. La verificación con una referencia Bitcoin local está
en ``blockchain/anchor_verification.py``.
Especificación: https://github.com/opentimestamps/python-opentimestamps
(``opentimestamps/core/timestamp.py`` y ``notary.py``) y https://opentimestamps.org.

    archivo  = MAGIC || version(varuint=1) || op_hash(0x08 = SHA-256) || digest(32) || timestamp
    timestamp con varias ramas = (0xff || rama)* || rama_final
    rama     = lo que devuelve el calendario en POST /digest (operaciones y atestación
               "pending", que apunta al calendario que luego tendrá la de Bitcoin)
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Callable, List, Optional, Sequence
from urllib.parse import urlsplit

from config import base_calendario, load_settings

logger = logging.getLogger(__name__)

# Cabecera fija de todo .ots: "\x00OpenTimestamps\x00\x00Proof\x00" + 8 bytes aleatorios fijos.
MAGIC = b"\x00OpenTimestamps\x00\x00Proof\x00\xbf\x89\xe2\xe8\x84\xe8\x92\x94"
VERSION = 1
OP_SHA256 = 0x08
TAG_FORK = 0xFF           # "hay otra rama después de esta"
MAX_INTENTOS = 5          # envíos fallidos permitidos por (bloque, calendario); luego queda failed
BACKOFF_BASE = 60.0       # segundos; tras el intento k se espera BASE * 2**(k-1)
MAX_EDAD_BLOQUE = 86_400  # no se ancla un bloque de más de un día (historia al sincronizar)
TAG_BITCOIN = bytes.fromhex("0588960d73d71901")   # atestación de Bitcoin
TAG_PENDING = bytes.fromhex("83dfe30d2ef90c8e")   # atestación pendiente en un calendario
MAX_RESPUESTA = 10_000    # un timestamp pendiente pesa unas decenas de bytes
MAX_PRUEBA_OTS = 100_000  # incluye las ramas de todos los calendarios
MAX_MENSAJE_OTS = 4096    # límite de operaciones del formato

Transport = Callable[[str, bytes], bytes]   # (url del calendario, digest) -> timestamp serializado


def digest_de_bloque(block_hash: str) -> bytes:
    """Los 32 bytes que se sellan: el hash del bloque (hex de 64 caracteres)."""
    digest = bytes.fromhex(block_hash)
    if len(digest) != 32:
        raise ValueError("el hash del bloque debe ser de 32 bytes")
    return digest


def construir_ots(digest: bytes, timestamps: Sequence[bytes]) -> bytes:
    """Arma un .ots válido con la respuesta de uno o más calendarios (una rama por calendario)."""
    if len(digest) != 32 or not timestamps:
        raise ValueError("se necesita un digest de 32 bytes y al menos un timestamp")
    ramas = []
    for ts in timestamps[:-1]:
        try:
            ramas.append(_rama_no_final(ts, digest))
        except ValueError:
            # Los recibos antiguos ilegibles siguen disponibles para descargar.
            ramas.append(bytes([TAG_FORK]) + ts)
    cuerpo = b"".join(ramas) + timestamps[-1]
    return MAGIC + bytes([VERSION, OP_SHA256]) + digest + cuerpo


class _RedireccionCalendario(urllib.request.HTTPRedirectHandler):
    """Solo sigue la misma operación OTS en una de las bases autorizadas."""

    def __init__(self, bases: set[str], ruta: str) -> None:
        self.destinos = {base + ruta for base in bases}

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Canoniza el origen, pero conserva la ruta de la operación byte por byte.
        partes = urlsplit(newurl)
        if partes.scheme != "https" or "?" in newurl or "#" in newurl:
            raise ValueError("redirección fuera de los calendarios autorizados")
        origen = base_calendario(f"{partes.scheme}://{partes.netloc}")
        destino = origen + partes.path
        if destino not in self.destinos:
            raise ValueError("redirección fuera de los calendarios autorizados")
        if req.get_method() == "POST" and code not in (307, 308):
            raise ValueError("la redirección debe conservar el envío del digest")
        return urllib.request.Request(destino, data=req.data, headers=req.headers,
                                      method=req.get_method())


def _bases_autorizadas(calendars: Optional[Sequence[str]]) -> set[str]:
    if calendars is None:
        calendars = load_settings().anchor_calendars
    return {base_calendario(cal) for cal in calendars}


def _peticion_calendario(calendar: str, ruta: str, calendars: Optional[Sequence[str]],
                        timeout: float, data: Optional[bytes] = None) -> bytes:
    base = base_calendario(calendar)
    bases = _bases_autorizadas(calendars)
    if base not in bases:
        raise ValueError("calendario no autorizado")
    headers = {"Accept": "application/vnd.opentimestamps.v1", "User-Agent": "upb-chain-anchor"}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(base + ruta, data=data, headers=headers)
    opener = urllib.request.build_opener(_RedireccionCalendario(bases, ruta))
    with opener.open(req, timeout=timeout) as respuesta:
        cuerpo = respuesta.read(MAX_RESPUESTA + 1)
    if not cuerpo or len(cuerpo) > MAX_RESPUESTA:
        raise ValueError("respuesta del calendario vacía o demasiado grande")
    return cuerpo


def transporte_http(calendar: str, digest: bytes, timeout: float = 10.0, *,
                    calendars: Optional[Sequence[str]] = None) -> bytes:
    """POST del digest crudo a una base HTTPS configurada."""
    return _peticion_calendario(calendar, "/digest", calendars, timeout, data=digest)


def responsable_pbft(ids: Sequence[str], mi_id: str, interval: int) -> Callable[[int], bool]:
    """Reparto determinista sin coordinación: el bloque ``index`` (múltiplo de ``interval``) lo
    ancla solo la réplica en la posición ``(index // interval) % n`` de la lista de réplicas.
    Un nodo que no es réplica nunca ancla. Todas las réplicas calculan lo mismo."""
    ids = list(ids)
    return lambda index: (mi_id in ids and interval > 0
                          and ids[(index // interval) % len(ids)] == mi_id)


def quien_ancla(ids: Sequence[str], index: int, interval: int) -> str:
    return ids[(index // interval) % len(ids)]


class AnchorService:
    """Decide cuándo anclar, envía a los calendarios y guarda el resultado en ``anchors``."""

    def __init__(self, store, interval: int, calendars: Sequence[str],
                 transport: Optional[Transport] = None, background: bool = True,
                 tip: Callable[[], int] = lambda: 0,
                 clock: Callable[[], float] = time.time,
                 responsable: Callable[[int], bool] = lambda index: True) -> None:
        self.store = store
        self.interval = interval
        self.calendars = list(calendars)
        self.transport = (transport if transport is not None else
                          partial(transporte_http, calendars=self.calendars))
        self.clock = clock
        self.tip = tip   # altura actual de la cadena
        # ¿le toca a este nodo anclar el bloque ``index``? (ver ``responsable_pbft``)
        self.responsable = responsable
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="anchor") \
            if background else None
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.interval > 0 and bool(self.calendars)

    def should_anchor(self, index: int) -> bool:
        return (self.enabled and index > 0 and index % self.interval == 0
                and self.responsable(index))

    def on_block(self, index: int, block_hash: str, timestamp: Optional[float] = None) -> None:
        """Llamado con cada bloque nuevo: si toca, sella (en segundo plano) y reintenta fallos.

        Regla contra anclar historia (sincronización, reorg larga): un bloque múltiplo de N solo
        se ancla si está a lo sumo a N bloques de la punta Y su ``timestamp`` (si se conoce) tiene
        menos de ``MAX_EDAD_BLOQUE`` segundos. Los reintentos no pasan por esta regla.
        """
        if not self.enabled:
            return
        if not self._es_reciente(index, timestamp):
            index = None
        self._run(self._work, index, block_hash)

    def _es_reciente(self, index: int, timestamp: Optional[float]) -> bool:
        if self.tip() - index > self.interval:
            return False
        return timestamp is None or self.clock() - timestamp <= MAX_EDAD_BLOQUE

    def retry_failed(self) -> None:
        """Reintenta los envíos fallidos (al arrancar y con cada bloque nuevo)."""
        if self.enabled:
            self._run(self._work, None, None)

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)

    # ── Interno ───────────────────────────────────────────────────────────────

    def _run(self, fn, *args) -> None:
        if self._pool is None:
            self._safe(fn, *args)
        else:
            self._pool.submit(self._safe, fn, *args)

    def _safe(self, fn, *args) -> None:
        try:
            fn(*args)
        except Exception as e:   # el anclaje jamás debe afectar al nodo
            logger.warning(f"Anclaje: error inesperado: {e}")

    def _work(self, index: Optional[int], block_hash: Optional[str]) -> None:
        with self._lock:
            filas = self.store.anchors()
            if index is not None and self.should_anchor(index):
                self._enviar(index, block_hash, self.calendars, filas)
            # Reintentos: filas fallidas cuyo bloque sigue en la cadena (no huérfanas).
            ahora = self.clock()
            for f in filas:
                espera = BACKOFF_BASE * 2 ** max(f["attempts"] - 1, 0)
                if (f["status"] == "failed" and f["calendar"] in self.calendars
                        and f["attempts"] < MAX_INTENTOS
                        and ahora - f["submitted_at"] >= espera):
                    self._enviar(f["block_index"], f["block_hash"], [f["calendar"]], [],
                                 f["attempts"])

    def _enviar(self, index: int, block_hash: str, calendars: List[str], existentes: list,
                intentos: int = 0) -> None:
        digest = digest_de_bloque(block_hash)
        # Cualquier fila previa (incluida failed) la maneja el reintento con su backoff.
        hechos = {f["calendar"] for f in existentes if f["block_hash"] == block_hash}
        for cal in calendars:
            if cal in hechos:
                continue
            ahora = self.clock()
            try:
                ots = self.transport(cal, digest)
                self.store.put_anchor(index, block_hash, cal, ahora, bytes(ots), "pending", intentos)
                logger.info(f"Anclaje: bloque {index} enviado a {cal}")
            except Exception as e:
                self.store.put_anchor(index, block_hash, cal, ahora, None, "failed", intentos + 1)
                logger.warning(f"Anclaje: falló el envío del bloque {index} a {cal}: {e}")

    # ── Lectura para la API ───────────────────────────────────────────────────

    def listado(self, from_block: int = 0, include_orphaned: bool = False) -> List[dict]:
        """Un elemento por bloque anclado, con el estado de cada calendario."""
        por_bloque: dict = {}
        for f in self.store.anchors(from_block, include_orphaned):
            b = por_bloque.setdefault((f["block_index"], f["block_hash"]), [])
            b.append(f)
        orden = {"upgraded": 3, "pending": 2, "failed": 1, "orphaned": 0}
        out = []
        for (idx, h), filas in por_bloque.items():
            mejor = max((f["status"] for f in filas), key=lambda s: orden.get(s, 0))
            out.append({"block_index": idx, "block_hash": h, "status": mejor,
                        "calendars": [{"calendar": f["calendar"], "status": f["status"],
                                       "submitted_at": f["submitted_at"]} for f in filas]})
        return out

    def ots_de_bloque(self, index: int, block_hash: str) -> Optional[bytes]:
        """.ots del bloque (con todas las ramas de calendarios que respondieron) o None."""
        ramas = [f["ots_bytes"] for f in self.store.anchors(index, exact=True)
                 if f["block_hash"] == block_hash
                 and f["ots_bytes"] and f["status"] in ("pending", "upgraded")]
        return construir_ots(digest_de_bloque(block_hash), ramas) if ramas else None


# ── Lectura de pruebas y actualización por calendario ───────────────────────

def _varuint(b: bytes, pos: int):
    n = 0
    for shift in range(0, 35, 7):
        if pos == len(b):
            raise ValueError("entero OTS truncado")
        byte = b[pos]
        pos += 1
        n |= (byte & 0x7F) << shift
        if not byte & 0x80:
            if n > 0xFFFFFFFF:
                raise ValueError("entero OTS fuera de rango")
            return n, pos
    raise ValueError("entero OTS fuera de rango")


def _varbytes(b: bytes, pos: int):
    n, pos = _varuint(b, pos)
    if pos + n > len(b):
        raise ValueError("timestamp truncado")
    return b[pos:pos + n], pos + n


def atestaciones(ts: bytes, msg: bytes, inicios_raiz: Optional[List[int]] = None):
    """Recorre el árbol OTS y entrega el mensaje calculado en cada atestación."""
    if len(ts) > MAX_PRUEBA_OTS:
        raise ValueError("prueba OTS demasiado grande")
    ramas = [(msg, True)]
    pos = 0
    while ramas:
        m, raiz = ramas.pop()
        inicio = pos
        if raiz and inicios_raiz is not None:
            inicios_raiz.append(pos)
        if ts[pos:pos + 1] == bytes([TAG_FORK]):
            ramas.append((m, raiz))
            pos += 1
        if pos >= len(ts):
            raise ValueError("timestamp truncado")
        tag = ts[pos]
        pos += 1
        if tag == 0x00:
            tipo = ts[pos:pos + 8]
            if len(tipo) != 8:
                raise ValueError("etiqueta de atestación OTS truncada")
            carga, pos = _varbytes(ts, pos + 8)
            if len(carga) > 8192:
                raise ValueError("atestación OTS inválida")
            yield inicio, pos, m, tipo, carga
            continue
        if tag == OP_SHA256:
            resultado = hashlib.sha256(m).digest()
        elif tag == 0x03:
            resultado = hashlib.new("ripemd160", m).digest()
        elif tag in (0xF0, 0xF1):
            arg, pos = _varbytes(ts, pos)
            if not arg:
                raise ValueError("argumento OTS vacío")
            resultado = m + arg if tag == 0xF0 else arg + m
        elif tag == 0xF2:
            resultado = m[::-1]
        elif tag == 0xF3:
            resultado = m.hex().encode("ascii")
        else:
            raise ValueError(f"operación OTS no soportada: {tag:#x}")
        if len(resultado) > MAX_MENSAJE_OTS:
            raise ValueError("mensaje OTS demasiado grande")
        ramas.append((resultado, False))
    if pos != len(ts):
        raise ValueError("datos adicionales tras el timestamp")


def _rama_no_final(ts: bytes, msg: bytes) -> bytes:
    """Marca el último elemento raíz como bifurcación para añadir otra rama."""
    inicios: List[int] = []
    for _ in atestaciones(ts, msg, inicios):
        pass
    ultimo = inicios[-1]
    return ts[:ultimo] + bytes([TAG_FORK]) + ts[ultimo:]


def pendientes(ts: bytes, msg: bytes) -> List[tuple]:
    """Atestaciones pendientes de un timestamp serializado que parte del mensaje ``msg``.

    Devuelve ``(inicio, fin, commitment, uri)``: el rango de bytes de la atestación y el mensaje
    (resultado de aplicar las operaciones al digest) que hay que pedir al calendario.
    """
    out: List[tuple] = []
    for inicio, fin, m, tipo, carga in atestaciones(ts, msg):
        if tipo == TAG_PENDING:
            out.append((inicio, fin, m, uri_pendiente(carga)))
    return out


def uri_pendiente(carga: bytes) -> str:
    uri, fin = _varbytes(carga, 0)
    if fin != len(carga) or not re.fullmatch(rb"[A-Za-z0-9._/:-]{1,1000}", uri):
        raise ValueError("URI OTS inválida")
    return uri.decode("ascii")


def altura_bitcoin(carga: bytes) -> int:
    altura, fin = _varuint(carga, 0)
    if fin != len(carga):
        raise ValueError("altura Bitcoin inválida")
    return altura


def actualizar_pendientes(store, fetch: Optional[Callable[[str, str], bytes]] = None, *,
                         calendars: Optional[Sequence[str]] = None) -> int:
    """Para cada anclaje ``pending``, pide a su calendario ``GET <uri>/timestamp/<commitment hex>``
    (``fetch(uri, commitment_hex)``), sustituye la atestación pendiente por la respuesta y marca
    ``upgraded`` si trae la atestación de Bitcoin. Un calendario que aún no la tiene (404, red)
    se omite. Devuelve cuántas filas pasaron a ``upgraded``."""
    bases = _bases_autorizadas(calendars)
    if fetch is None:
        fetch = partial(fetch_http, calendars=tuple(bases))
    mejoradas = 0
    for f in store.anchors():
        if f["status"] != "pending" or not f["ots_bytes"]:
            continue
        ots, bitcoin = f["ots_bytes"], False
        try:
            if base_calendario(f["calendar"]) not in bases:
                continue
            lista = pendientes(ots, digest_de_bloque(f["block_hash"]))
        except ValueError as e:
            logger.warning(f"Anclaje: timestamp ilegible del bloque {f['block_index']}: {e}")
            continue
        for inicio, fin, commitment, uri in reversed(lista):
            try:
                base = base_calendario(uri)
                if base not in bases:
                    continue
                resp = fetch(base, commitment.hex())
                alturas = [altura_bitcoin(carga)
                           for _, _, _, tipo, carga in atestaciones(resp, commitment)
                           if tipo == TAG_BITCOIN]
                if alturas and ots[inicio] == TAG_FORK:
                    resp = _rama_no_final(resp, commitment)
            except Exception as e:
                logger.info("Anclaje: prueba pendiente no disponible (%s)", type(e).__name__)
                continue
            if alturas:
                ots = ots[:inicio] + resp + ots[fin:]
                bitcoin = True
        if bitcoin:
            store.put_anchor(f["block_index"], f["block_hash"], f["calendar"],
                             f["submitted_at"], ots, "upgraded", f["attempts"])
            mejoradas += 1
    return mejoradas


def fetch_http(uri: str, commitment_hex: str, timeout: float = 10.0, *,
               calendars: Optional[Sequence[str]] = None) -> bytes:
    """Consulta el compromiso de la atestación en uno de los calendarios vigentes."""
    if not commitment_hex or any(c not in "0123456789abcdef" for c in commitment_hex):
        raise ValueError("compromiso OTS no hexadecimal")
    return _peticion_calendario(uri, "/timestamp/" + commitment_hex, calendars, timeout)
