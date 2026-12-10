"""Tests de la idea 3: anclaje público con OpenTimestamps. NUNCA tocan la red:
el transporte hacia los calendarios es un doble inyectado."""
from email.message import Message
from io import BytesIO
from urllib.request import HTTPHandler, HTTPSHandler
from urllib.response import addinfourl

import httpx
import pytest

from blockchain.anchoring import (
    AnchorService, MAGIC, construir_ots, digest_de_bloque, transporte_http)
from blockchain.core.storage import ChainStore
from config import build_settings
from tests.helpers import make_app, mine_and_add
import hashlib
from blockchain.anchoring import (
    MAX_INTENTOS, TAG_BITCOIN, TAG_PENDING, actualizar_pendientes, pendientes)
from tests.test_storage import _dos_ramas, _nuevo

CAL_A, CAL_B = "https://cal-a.test", "https://cal-b.test"
# Respuesta típica de un calendario (timestamp serializado): una atestación "pending":
#   0x00 | tag 83dfe30d2ef90c8e | varbytes( varbytes(uri) )
URI = b"https://cal-a.test"
RESP_A = (bytes.fromhex("0083dfe30d2ef90c8e") + bytes([len(URI) + 1, len(URI)]) + URI)
RESP_B = bytes.fromhex("f010") + b"\x11" * 16 + bytes.fromhex("0083dfe30d2ef90c8e0301") + b"\x02b"


class Calendarios:
    """Transporte falso: registra las llamadas y falla si el calendario está en ``caidos``."""

    def __init__(self):
        self.llamadas, self.caidos = [], set()

    def __call__(self, calendar, digest):
        self.llamadas.append((calendar, digest))
        if calendar in self.caidos:
            raise OSError("calendario caído")
        return RESP_A if calendar == CAL_A else RESP_B


def _servicio(store, fake, interval=2, cals=(CAL_A, CAL_B)):
    return AnchorService(store, interval, cals, transport=fake, background=False,
                         clock=lambda: 1000.0)


def test_apagado_por_defecto(tmp_path):
    assert build_settings(False).anchor_interval == 0
    app = make_app(tmp_path)
    assert app.state.node.anchors is None


def test_formato_ots_contra_la_especificacion():
    """Bytes esperados armados a mano desde la especificación de OpenTimestamps
    (python-opentimestamps, core/timestamp.py): magic de 31 bytes, versión 1, op SHA-256
    (0x08), digest, y el timestamp del calendario; varias ramas se separan con 0xff."""
    magic = bytes.fromhex("004f70656e54696d657374616d7073" "00" "0050726f6f6600"
                          "bf89e2e884e89294")
    assert MAGIC == magic and len(MAGIC) == 31
    digest = bytes(range(32))
    esperado = magic + b"\x01" + b"\x08" + digest + RESP_A
    assert construir_ots(digest, [RESP_A]) == esperado
    assert construir_ots(digest, [RESP_A, RESP_B]) == \
        magic + b"\x01\x08" + digest + b"\xff" + RESP_A + RESP_B
    with pytest.raises(ValueError):
        construir_ots(b"corto", [RESP_A])


def test_digest_es_el_hash_del_bloque():
    h = "ab" * 32
    assert digest_de_bloque(h) == bytes.fromhex(h)
    with pytest.raises(ValueError):
        digest_de_bloque("ab" * 16)


def test_interval_solo_sella_multiplos_y_persiste(tmp_path):
    bc = _nuevo(tmp_path / "a")
    fake = Calendarios()
    svc = _servicio(bc.store, fake, interval=2)
    for _ in range(3):
        assert mine_and_add(bc)[0]
        b = bc.chain[-1]
        svc.on_block(b.header.index, b.hash)
    assert [c for c, _ in fake.llamadas] == [CAL_A, CAL_B]       # solo el bloque 2
    assert fake.llamadas[0][1] == bytes.fromhex(bc.chain[2].hash)
    filas = bc.store.anchors()
    assert {(f["block_index"], f["calendar"], f["status"]) for f in filas} == \
        {(2, CAL_A, "pending"), (2, CAL_B, "pending")}
    bc.store.close()
    # Reinicio: la tabla sigue ahí y un bloque repetido no se vuelve a enviar.
    store = ChainStore(tmp_path / "a" / "chain.db")
    svc2 = _servicio(store, fake)
    svc2.on_block(2, bc.chain[2].hash)
    assert len(fake.llamadas) == 2
    ots = svc2.ots_de_bloque(2, bc.chain[2].hash)
    assert ots == construir_ots(bytes.fromhex(bc.chain[2].hash), [RESP_A, RESP_B])
    store.close()


def test_base_anterior_sin_tabla_anchors(tmp_path):
    """Una chain.db creada antes de la idea 3 se abre y gana la tabla."""
    import sqlite3
    bc = _nuevo(tmp_path / "v")
    bc.store.close()
    con = sqlite3.connect(tmp_path / "v" / "chain.db")
    con.execute("DROP TABLE anchors")
    con.commit(); con.close()
    store = ChainStore(tmp_path / "v" / "chain.db")
    assert store.anchors() == []
    store.close()


def test_fallo_se_registra_y_se_reintenta(tmp_path):
    bc = _nuevo(tmp_path / "a")
    fake = Calendarios()
    fake.caidos.add(CAL_B)
    svc = _servicio(bc.store, fake)
    for _ in range(2):
        assert mine_and_add(bc)[0]
    svc.on_block(2, bc.chain[2].hash)
    estados = {f["calendar"]: f["status"] for f in bc.store.anchors()}
    assert estados == {CAL_A: "pending", CAL_B: "failed"}
    fake.caidos.clear()
    svc.retry_failed()                                # sin esperar el backoff: no reintenta
    assert {f["calendar"]: f["status"] for f in bc.store.anchors()}[CAL_B] == "failed"
    svc.clock = lambda: 1000.0 + 61
    svc.retry_failed()
    assert {f["calendar"]: f["status"] for f in bc.store.anchors()} == \
        {CAL_A: "pending", CAL_B: "pending"}
    assert svc.listado()[0]["status"] == "pending"


def test_todos_caidos_no_lanza_ni_da_ots(tmp_path):
    bc = _nuevo(tmp_path / "a")
    fake = Calendarios()
    fake.caidos.update({CAL_A, CAL_B})
    svc = _servicio(bc.store, fake)
    for _ in range(2):
        assert mine_and_add(bc)[0]
    svc.on_block(2, bc.chain[2].hash)                 # no lanza
    assert svc.listado()[0]["status"] == "failed"
    assert svc.ots_de_bloque(2, bc.chain[2].hash) is None


def test_reorg_marca_huerfanos_los_anclajes(tmp_path):
    a, b = _dos_ramas(tmp_path)                       # a: 2 bloques, b: 4 bloques
    fake = Calendarios()
    svc = _servicio(a.store, fake, cals=(CAL_A,))
    hash_viejo = a.chain[2].hash
    svc.on_block(2, hash_viejo)
    assert svc.listado()[0]["status"] == "pending"
    ok, why = a.replace_chain([blk.to_dict() for blk in b.chain])
    assert ok, why
    assert svc.listado() == []                        # ignorado por defecto
    huerfano = svc.listado(include_orphaned=True)
    assert huerfano[0]["block_hash"] == hash_viejo and huerfano[0]["status"] == "orphaned"
    svc.on_block(4, a.chain[4].hash)                  # el bloque nuevo sí se ancla
    assert [x["block_index"] for x in svc.listado()] == [4]


@pytest.fixture
def calendario_simulado(monkeypatch):
    """Registra peticiones HTTPS sin abrir sockets, incluido el seguimiento real de Location."""
    respuestas, peticiones = [], []
    monkeypatch.setenv("no_proxy", "*")

    def abrir(handler, req):
        peticiones.append((req.full_url, req.get_method(), req.data, req.get_header("Accept")))
        codigo, destino, cuerpo = respuestas.pop(0)
        headers = Message()
        if destino:
            headers["Location"] = destino
        resp = addinfourl(BytesIO(cuerpo), headers, req.full_url, codigo)
        resp.msg = "Respuesta simulada"
        return resp

    monkeypatch.setattr(HTTPHandler, "http_open", abrir)
    monkeypatch.setattr(HTTPSHandler, "https_open", abrir)
    return respuestas, peticiones


@pytest.mark.parametrize("metodo", ["POST", "GET"])
@pytest.mark.parametrize("permitido", [True, False], ids=["otra-base-autorizada", "otra-ruta"])
def test_redireccion_conserva_operacion_y_bases_configuradas(calendario_simulado, monkeypatch,
                                                            metodo, permitido):
    from blockchain.anchoring import fetch_http

    base = "https://calendario.test"
    monkeypatch.setenv("ANCHOR_CALENDARS", f"{base}/uno/,{base}/dos")
    digest = b"\x01" * 32
    ruta = "/digest" if metodo == "POST" else "/timestamp/" + digest.hex()
    destino = ("/dos" if permitido else "/tres") + ruta
    respuestas, peticiones = calendario_simulado
    respuestas.extend([(307, destino, b""), (200, None, RESP_A)])

    def consultar():
        if metodo == "POST":
            return transporte_http(base + "/uno", digest)
        return fetch_http(base + "/uno", digest.hex())

    urls = [base + "/uno" + ruta]
    if permitido:
        assert consultar() == RESP_A
        urls.append(base + destino)
    else:
        with pytest.raises(ValueError, match="redirección"):
            consultar()
    datos = digest if metodo == "POST" else None
    assert peticiones == [(url, metodo, datos, "application/vnd.opentimestamps.v1") for url in urls]


def test_redireccion_absoluta_usa_origen_https_equivalente(calendario_simulado, monkeypatch):
    monkeypatch.setenv("ANCHOR_CALENDARS", CAL_A)
    respuestas, peticiones = calendario_simulado
    respuestas.extend([(308, "https://CAL-A.TEST:443/digest", b""), (200, None, RESP_A)])
    digest = b"a" * 32
    assert transporte_http(CAL_A, digest) == RESP_A
    assert [(url, metodo, datos) for url, metodo, datos, _ in peticiones] == [
        (CAL_A + "/digest", "POST", digest), (CAL_A + "/digest", "POST", digest),
    ]


@pytest.mark.parametrize("codigo,destino", [
    (307, CAL_B + "/digest"), (307, "http://cal-a.test/digest"), (302, CAL_A + "/digest"),
])
def test_redireccion_denegada_no_se_envia(calendario_simulado, monkeypatch, codigo, destino):
    monkeypatch.setenv("ANCHOR_CALENDARS", CAL_A)
    respuestas, peticiones = calendario_simulado
    respuestas.extend([(codigo, destino, b""), (200, None, RESP_A)])
    with pytest.raises(ValueError, match="redirección"):
        transporte_http(CAL_A, b"a" * 32)
    assert [r[0] for r in peticiones] == [CAL_A + "/digest"]


@pytest.mark.asyncio
async def test_api_anchors_end_to_end(tmp_path):
    app = make_app(tmp_path, anchor_interval=2, anchor_calendars=[CAL_A])
    node = app.state.node
    fake = Calendarios()
    node.anchors.transport = fake
    node.anchors._pool = None                         # envío síncrono en el test
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://127.0.0.1") as c:
        assert (await c.get("/anchors")).json()["anchors"] == []
        assert (await c.get("/anchors/2.ots")).status_code == 404
        for _ in range(2):
            assert mine_and_add(node.blockchain)[0]
            node.announce_block(node.blockchain.chain[-1].to_dict())
        lista = (await c.get("/anchors")).json()
        assert lista["enabled"] and lista["anchors"][0]["block_index"] == 2
        assert lista["anchors"][0]["status"] == "pending"
        assert (await c.get("/anchors?from_block=3")).json()["anchors"] == []
        r = await c.get("/anchors/2.ots")
        assert r.status_code == 200
        assert r.content == construir_ots(
            bytes.fromhex(node.blockchain.chain[2].hash), [RESP_A])
        assert (await c.get("/anchors/1.ots")).status_code == 404


@pytest.mark.asyncio
async def test_api_con_anclaje_apagado(tmp_path):
    app = make_app(tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://127.0.0.1") as c:
        assert (await c.get("/anchors")).json() == {"enabled": False, "anchors": []}
        assert (await c.get("/anchors/1.ots")).status_code == 404


def test_reintentos_acotados_con_backoff_exponencial(tmp_path):
    bc = _nuevo(tmp_path / "a")
    fake = Calendarios()
    fake.caidos.add(CAL_A)
    svc = _servicio(bc.store, fake, cals=(CAL_A,))
    for _ in range(2):
        assert mine_and_add(bc)[0]
    svc.on_block(2, bc.chain[2].hash)                 # intento 1 (t=1000)
    t = 1000.0
    for k in range(1, 12):
        t += 60 * 2 ** (k - 1)                        # justo el backoff tras el intento k
        svc.clock = lambda t=t: t
        svc.retry_failed()
    fila = bc.store.anchors()[0]
    assert fila["status"] == "failed" and fila["attempts"] == MAX_INTENTOS
    assert len(fake.llamadas) == MAX_INTENTOS         # tras el tope ya no se llama


def test_no_ancla_historia_al_sincronizar(tmp_path):
    bc = _nuevo(tmp_path / "a")
    fake = Calendarios()
    svc = _servicio(bc.store, fake, cals=(CAL_A,))
    svc.tip = lambda: 50
    svc.on_block(2, "aa" * 32)                        # a 48 bloques de la punta: historia
    svc.on_block(48, "bb" * 32, timestamp=1000.0 - 3 * 86_400)   # cerca de la punta, pero viejo
    assert fake.llamadas == []
    svc.on_block(50, "cc" * 32, timestamp=990.0)      # en la punta y reciente
    assert [d for _, d in fake.llamadas] == [bytes.fromhex("cc" * 32)]


def _bloque_pendiente(tmp_path, ts_bytes, calendario=CAL_A):
    bc = _nuevo(tmp_path / "a")
    for _ in range(2):
        assert mine_and_add(bc)[0]
    h = bc.chain[2].hash
    bc.store.put_anchor(2, h, calendario, 1000.0, ts_bytes, "pending", 1)
    return bc, h


def test_pendientes_calcula_el_commitment_de_la_cadena_de_ops():
    digest = bytes(range(32))
    # append(0x0102) -> sha256 -> pending(uri): commitment = sha256(digest || 0102)
    ts = bytes([0xF0, 2, 1, 2, 0x08]) + RESP_A
    (ini, fin, com, uri), = pendientes(ts, digest)
    assert com == hashlib.sha256(digest + b"\x01\x02").digest()
    assert uri == URI.decode() and ts[ini:fin] == RESP_A and fin == len(ts)


def test_actualizar_pendientes_marca_upgraded_con_atestacion_bitcoin(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ANCHOR_CALENDARS", CAL_A)
    from scripts.actualizar_anclajes import main

    bc, h = _bloque_pendiente(tmp_path, RESP_A)
    # Atestación de Bitcoin: 0x00 | tag | varbytes(varuint altura 42).
    prueba = b"\x00" + TAG_BITCOIN + b"\x01\x2a"
    vistos = []

    def fetch(uri, commitment_hex):
        vistos.append((uri, commitment_hex))
        if len(vistos) == 1:
            raise OSError("404: aún no")                # primera pasada: no listo
        return prueba

    assert actualizar_pendientes(bc.store, fetch) == 0
    assert bc.store.anchors()[0]["status"] == "pending"
    assert main(["--data-dir", str(bc.data_dir)], fetch=fetch) == 0
    salida = capsys.readouterr().out
    assert "Pruebas actualizadas por los calendarios: 1" in salida
    assert "verificación en Bitcoin se realiza por separado" in salida
    assert "confirmad" not in salida.lower()
    fila = bc.store.anchors()[0]
    assert vistos[0] == (URI.decode(), h)              # commitment = digest (sin ops)
    assert fila["status"] == "upgraded" and fila["ots_bytes"] == prueba
    assert actualizar_pendientes(bc.store, fetch) == 0  # idempotente


@pytest.mark.parametrize("base_fila,uri", [
    (CAL_A, CAL_B), (CAL_B, CAL_A), (CAL_A, CAL_A + "/otra-base"),
])
def test_cli_omite_destinos_fuera_de_configuracion(tmp_path, monkeypatch, base_fila, uri):
    from scripts.actualizar_anclajes import main

    monkeypatch.setenv("ANCHOR_CALENDARS", CAL_A)
    base = uri.encode()
    recibo = b"\x00" + TAG_PENDING + bytes([len(base) + 1, len(base)]) + base
    bc, h = _bloque_pendiente(tmp_path, recibo, base_fila)
    antes = bc.store.anchors()
    llamadas = []

    def consultar(base, compromiso):
        llamadas.append((base, compromiso))
        return RESP_A

    try:
        assert main(["--data-dir", str(bc.data_dir)], fetch=consultar) == 0
        assert llamadas == []
        assert bc.store.anchors() == antes
        svc = _servicio(bc.store, consultar, cals=(CAL_A,))
        assert svc.ots_de_bloque(2, h) == construir_ots(bytes.fromhex(h), [recibo])
    finally:
        bc.close()


def test_servicio_y_cli_comparten_politica_de_destinos(tmp_path, calendario_simulado, monkeypatch):
    from scripts.actualizar_anclajes import main

    monkeypatch.setenv("ANCHOR_CALENDARS", CAL_B)
    bc = _nuevo(tmp_path / "a")
    for _ in range(2):
        assert mine_and_add(bc)[0]
    h = bc.chain[2].hash
    servicio = AnchorService(bc.store, 2, [CAL_A], background=False)
    respuestas, peticiones = calendario_simulado
    respuestas.extend([(200, None, RESP_A), (307, CAL_B + "/timestamp/" + h, b"")])
    try:
        servicio.on_block(2, h)
        antes = bc.store.anchors()
        assert antes[0]["status"] == "pending"
        monkeypatch.setenv("ANCHOR_CALENDARS", CAL_A)
        assert main(["--data-dir", str(bc.data_dir)]) == 0
        assert [(url, metodo) for url, metodo, _, _ in peticiones] == [
            (CAL_A + "/digest", "POST"), (CAL_A + "/timestamp/" + h, "GET"),
        ]
        assert bc.store.anchors() == antes
        assert servicio.ots_de_bloque(2, h) == construir_ots(bytes.fromhex(h), [RESP_A])
    finally:
        servicio.close()
        bc.close()


def test_configuracion_solo_admite_bases_https():
    from config import ConfigError

    with pytest.raises(ConfigError, match="ANCHOR_CALENDARS"):
        build_settings(False, anchor_calendars=["http://calendario.test/uno"])
    assert build_settings(False, anchor_calendars=[]).anchor_calendars == []


def test_actualizar_sin_atestacion_bitcoin_sigue_pendiente(tmp_path, monkeypatch):
    monkeypatch.setenv("ANCHOR_CALENDARS", CAL_A)
    bc, _ = _bloque_pendiente(tmp_path, RESP_A)
    assert actualizar_pendientes(bc.store, lambda u, c: RESP_B) == 0
    assert bc.store.anchors()[0]["status"] == "pending"


def test_actualizar_ignora_el_tag_bitcoin_dentro_de_una_operacion(tmp_path, monkeypatch):
    monkeypatch.setenv("ANCHOR_CALENDARS", CAL_A)
    bc, _ = _bloque_pendiente(tmp_path, RESP_A)
    prueba = b"\xf0\x08" + TAG_BITCOIN + RESP_A
    try:
        assert actualizar_pendientes(bc.store, lambda u, c: prueba) == 0
        assert bc.store.anchors()[0]["ots_bytes"] == RESP_A
    finally:
        bc.close()


def test_actualizar_conserva_una_bifurcacion_del_calendario(tmp_path, monkeypatch):
    monkeypatch.setenv("ANCHOR_CALENDARS", CAL_A)
    otra = RESP_A.replace(b"cal-a", b"cal-b")
    bc, digest = _bloque_pendiente(tmp_path, b"\xff" + RESP_A + otra)
    completada = b"\x00" + TAG_BITCOIN + b"\x01\x2a"
    respuesta = b"\xff" + completada + RESP_A
    try:
        assert actualizar_pendientes(bc.store, lambda u, c: respuesta) == 1
        recibo = bc.store.anchors()[0]["ots_bytes"]
        assert recibo == b"\xff" + completada + b"\xff" + RESP_A + otra
        assert len(pendientes(recibo, bytes.fromhex(digest))) == 2
    finally:
        bc.close()


# ── Una sola réplica ancla cada bloque (P2-anclaje) ───────────────────────────

def test_pbft_una_sola_replica_ancla_cada_bloque():
    from blockchain.anchoring import quien_ancla, responsable_pbft
    ids = ["r1", "r2", "r3", "r4"]
    resp = {i: responsable_pbft(ids, i, 5) for i in ids}
    for index in range(5, 85, 5):
        duenos = [i for i in ids if resp[i](index)]
        assert duenos == [quien_ancla(ids, index, 5)]
    # rota: no ancla siempre la misma
    assert {quien_ancla(ids, i, 5) for i in range(5, 45, 5)} == set(ids)
    assert not responsable_pbft(ids, "observador", 5)(5)


def test_servicio_no_responsable_no_envia(tmp_path):
    fake = Calendarios()
    store = ChainStore(tmp_path / "c.db")
    s = AnchorService(store, 2, [CAL_A], transport=fake, background=False,
                      clock=lambda: 1000.0, responsable=lambda i: False)
    s.on_block(2, "ab" * 32)
    assert fake.llamadas == []
    store.close()


def test_anchor_role_never_y_validacion(tmp_path):
    with pytest.raises(Exception):
        build_settings(anchor_role="x")
    app = make_app(tmp_path, anchor_interval=2, anchor_calendars=[CAL_A], anchor_role="never")
    node = app.state.node
    fake = Calendarios()
    node.anchors.transport = fake
    node.anchors._pool = None
    for _ in range(2):
        assert mine_and_add(node.blockchain)[0]
        node.announce_block(node.blockchain.chain[-1].to_dict())
    assert fake.llamadas == []
