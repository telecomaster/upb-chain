"""P1-1: PBFT con 4 apps reales en el mismo proceso (app factory + P2P en loopback).

Cada prueba arranca las réplicas que necesita con ``ClienteASGI`` (lifespan: P2P,
transporte PBFT y temporizadores). Toda espera está acotada (``esperar``).
"""
import contextlib
import json
import shutil
import socket
import time

import pytest
from api.cliente_asgi import ClienteASGI

from blockchain.consensus.pbft import COMMIT, PRE_PREPARE, sign_message
from blockchain.core.block import Block, BlockHeader
from blockchain.core.wallet import Wallet
from tests.helpers import make_app

pytestmark = pytest.mark.integration

TIMEOUT_VISTA = 1.0


def _puertos_libres(n):
    socks = []
    for _ in range(n):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        socks.append(s)
    puertos = [s.getsockname()[1] for s in socks]
    for s in socks:
        s.close()
    return puertos


def esperar(cond, limite=10.0, paso=0.05):
    fin = time.time() + limite
    while time.time() < fin:
        if cond():
            return True
        time.sleep(paso)
    return cond()


class RedPBFT:
    """4 réplicas PBFT (r0..r3) con llaves, lista de réplicas y apps sin arrancar."""

    def __init__(self, tmp_path, n=4, **extra):
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.ids = [f"r{i}" for i in range(n)]
        self.puertos = _puertos_libres(n)
        self.wallets = [Wallet.generate() for _ in range(n)]
        self.lista = tmp_path / "pbft_replicas.json"
        with open(self.lista, "w", encoding="utf-8") as f:
            json.dump({"replicas": [
                {"id": rid, "address": f"127.0.0.1:{p}", "public_key": w.public_key_hex}
                for rid, p, w in zip(self.ids, self.puertos, self.wallets)]}, f)
        self.apps = {}
        for i, rid in enumerate(self.ids):
            llave = tmp_path / f"{rid}_pbft.json"
            self.wallets[i].export(str(llave))
            self.apps[rid] = make_app(
                tmp_path, rid, consensus="pbft", node_host="127.0.0.1",
                node_advertise_host="127.0.0.1", node_port=self.puertos[i],
                pbft_replicas_file=str(self.lista), pbft_key_file=str(llave),
                pbft_view_timeout=TIMEOUT_VISTA, pbft_batch_interval=0.05, **extra)
        self.clientes = {}
        self._pila = contextlib.ExitStack()

    def iniciar(self, *ids):
        for rid in ids:
            self.clientes[rid] = self._pila.enter_context(ClienteASGI(self.apps[rid]))
        for rid in ids:   # pares activos: el gossip de TXs llega a todos los vivos
            vivos = len(self.clientes) - 1
            assert esperar(lambda r=rid, v=vivos: self.nodo(r).p2p.get_network_stats()
                           ["active_peers"] >= v, 10), f"{rid} sin pares"

    def cerrar(self):
        self._pila.close()

    def nodo(self, rid):
        return self.apps[rid].state.node

    def altura(self, rid):
        return self.nodo(rid).blockchain.height

    def enviar_tx(self, rid, i=0):
        w = Wallet.generate()
        r = self.clientes[rid].post("/transactions", json={
            "type": "DATA_RECORD", "sender": w.address, "recipient": "UPB_DEST",
            "payload": {"dato": f"registro {i}"}, "private_key_hex": w.private_key_hex})
        assert r.status_code == 200, r.text
        return r.json()["tx_id"]


@pytest.fixture
def red(tmp_path):
    red = RedPBFT(tmp_path)
    yield red
    red.cerrar()


def test_metrics_pbft_cuenta_sin_recorrer_la_cadena(red, monkeypatch):
    from api.app import create_app

    app = red.apps["r0"]
    nodo = red.nodo("r0")
    cadena = nodo.blockchain
    visitas = []
    trabajo_bloque = cadena.block_work

    def contar(bloque):
        visitas.append(bloque.header.index)
        return trabajo_bloque(bloque)

    def comprobar_scrape(app, altura):
        with monkeypatch.context() as parche:
            parche.setattr(type(cadena), "block_work", staticmethod(contar))
            respuesta = ClienteASGI(app).get("/metrics")
        assert respuesta.status_code == 200
        lineas = respuesta.text.splitlines()
        assert f"upb_chain_height {altura}.0" in lineas
        assert f"upb_chain_work {altura + 1}.0" in lineas

    try:
        comprobar_scrape(app, 0)
        for altura in (1, 2):
            bloque = cadena.create_candidate_block()
            assert bloque.header.difficulty == bloque.header.nonce == 0
            certificado = {"view": 0, "seq": altura, "digest": bloque.hash, "commits": [
                sign_message({"replica": rid, "type": COMMIT, "view": 0, "seq": altura,
                              "digest": bloque.hash}, billetera.private_key_hex)
                for rid, billetera in zip(red.ids[:3], red.wallets[:3])
            ]}
            assert not cadena.add_block(bloque)[0]
            comprobar_scrape(app, altura - 1)
            assert cadena.add_block(bloque, certificado) == (True, "OK")
            comprobar_scrape(app, altura)
    finally:
        cadena.close()

    reabierta = create_app(nodo.settings)
    try:
        comprobar_scrape(reabierta, 2)
    finally:
        reabierta.state.node.blockchain.close()

    assert visitas == []


def _verificar_prueba_cli(c, tx_id, red, capsys):
    """scripts/verificar_prueba.py (main) contra la red PBFT: comprueba el certificado, no el PoW."""
    import importlib.util
    import sys
    from pathlib import Path
    import httpx
    from deploy.explorador_proxy import RUTAS

    ruta = Path(__file__).resolve().parent.parent / "scripts" / "verificar_prueba.py"
    spec = importlib.util.spec_from_file_location("verificar_prueba_cli", ruta)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    real = httpx.get
    httpx.get = lambda url, timeout=None: c.get(url.replace("http://nodo", ""))
    try:
        capsys.readouterr()
        sys.argv = ["verificar_prueba.py", tx_id, "--base-url", "http://nodo"]
        assert mod.main() == 0
        salida = capsys.readouterr().out
        assert "certificado PBFT" in salida and "no aplica (PBFT)" in salida
        assert "prueba de trabajo correcta" not in salida and "informado por el propio nodo" in salida
        # El explorador privado devuelve un 404 HTML fuera de sus rutas públicas.
        consultas = []

        def consultar_explorador(url, timeout=None):
            ruta = url.removeprefix("http://nodo")
            consultas.append(ruta)
            if not RUTAS.fullmatch(ruta):
                return httpx.Response(404, text="<html><title>Not Found</title></html>",
                                      headers={"Content-Type": "text/html"})
            return c.get(ruta)

        httpx.get = consultar_explorador
        sys.argv = ["verificar_prueba.py", tx_id, "--base-url", "http://nodo", "--replicas", str(red.lista)]
        assert mod.main() == 0 and "del archivo" in capsys.readouterr().out
        assert consultas == [f"/tx/{tx_id}/proof", "/blocks/1", "/blocks/1/certificate"]
        # Un intermediario puede responder con una prueba válida de otra transacción.
        otro_tx_id = "0" * 64
        httpx.get = lambda url, timeout=None: consultar_explorador(url.replace(otro_tx_id, tx_id))
        sys.argv = ["verificar_prueba.py", otro_tx_id, "--base-url", "http://nodo", "--replicas", str(red.lista)]
        assert mod.main() == 1 and "transacción solicitada" in capsys.readouterr().out
        # ... y con una lista ajena el certificado se rechaza.
        httpx.get = consultar_explorador
        ajena = red.lista.with_name("ajena.json")
        ajena.write_text(json.dumps({"replicas": [
            {"id": rid, "public_key": Wallet.generate().public_key_hex} for rid in red.ids]}), encoding="utf-8")
        sys.argv = ["verificar_prueba.py", tx_id, "--base-url", "http://nodo", "--replicas", str(ajena)]
        assert mod.main() == 1 and "certificado PBFT inválido" in capsys.readouterr().out
    finally:
        httpx.get = real


def test_caso_normal_4_replicas_consenso_api_metricas_y_eventos(red, capsys):
    capsys_salida = capsys
    eventos = []
    for rid in red.ids:
        bus = red.nodo(rid).events
        original = bus.publish
        bus.publish = lambda ev, data=None, o=original: (eventos.append((ev, data)), o(ev, data))
    red.iniciar(*red.ids)
    tx_id = red.enviar_tx("r1")
    assert esperar(lambda: all(red.altura(r) == 1 for r in red.ids), 10)
    hashes = {red.nodo(r).blockchain.last_block.hash for r in red.ids}
    assert len(hashes) == 1
    for rid in red.ids:
        bc = red.nodo(rid).blockchain
        assert bc.get_transaction(tx_id) is not None
        assert bc.check_certificate(bc.last_block, bc.certificates[1]) == (True, "OK")
    c = red.clientes["r2"]
    estadisticas = c.get("/stats")
    assert estadisticas.status_code == 200
    assert estadisticas.json()["mining"]["difficulty_bits"] == 0
    estado = c.get("/consensus").json()
    assert estado["mode"] == "pbft" and estado["view"] == 0 and estado["primary"] == "r0"
    assert estado["last_committed_seq"] == 1 and (estado["n"], estado["f"]) == (4, 1)
    assert [x["id"] for x in estado["replicas"]] == red.ids
    cert = c.get("/blocks/1/certificate").json()
    assert cert["signers"] >= estado["quorum"] and len(cert["commits"]) == cert["signers"]
    if shutil.which("node"):    # el kiosco (JS) verifica el certificado real contra las llaves de /consensus
        import subprocess
        from tests.test_kiosco import JS_LOCAL
        bloque = c.get("/blocks/1").json()
        bloque.pop("anomaly", None)
        caso = {"id": "x", "tx_id": tx_id, "bloque": bloque, "prueba": c.get(f"/tx/{tx_id}/proof").json(),
                "consenso": estado, "cert": cert}
        res = subprocess.run(["node", str(JS_LOCAL)], input=json.dumps({"casos": [caso]}).encode("utf-8"),
                             capture_output=True, timeout=60, check=True)
        checks = json.loads(res.stdout.decode("utf-8"))[0]["checks"]
        pbft = [x for x in checks if "Certificado PBFT" in x["texto"]]
        assert pbft and pbft[0]["ok"] is True
        assert [x["texto"] for x in checks if x["ok"] is False] == [
            x["texto"] for x in checks if "ID de la credencial" in x["texto"]]   # solo falla el ID (la TX no es una credencial)
    _verificar_prueba_cli(c, tx_id, red, capsys_salida)
    r = c.post("/blocks/mine", json={"miner_address": "M"})
    assert r.status_code == 409 and "PBFT" in r.json()["detail"]
    metricas = c.get("/metrics").text
    assert 'upb_consensus_info{mode="pbft"} 1.0' in metricas
    assert "upb_pbft_view 0.0" in metricas and "upb_pbft_committed_seq 1.0" in metricas
    fases = {d["phase"] for ev, d in eventos if ev == "pbft_phase"}
    assert {"PRE_PREPARE", "PREPARED", "COMMITTED"} <= fases


def test_una_replica_caida_confirma_y_la_tardia_sincroniza_certificados(red):
    red.iniciar("r0", "r1", "r2")
    red.enviar_tx("r0")
    assert esperar(lambda: all(red.altura(r) == 1 for r in ("r0", "r1", "r2")), 10)
    # r3 llega tarde: HANDSHAKE → GET_HASHES/GET_BLOCKS con certificados → replace_chain los verifica.
    red.iniciar("r3")
    assert esperar(lambda: red.altura("r3") == 1, 10)
    bc3 = red.nodo("r3").blockchain
    assert bc3.last_block.hash == red.nodo("r0").blockchain.last_block.hash
    assert bc3.check_certificate(bc3.last_block, bc3.certificates[1]) == (True, "OK")
    # Y ya participa: el siguiente bloque se confirma en las 4.
    red.enviar_tx("r3", 1)
    assert esperar(lambda: all(red.altura(r) == 2 for r in red.ids), 10)


def test_primario_caido_cambio_de_vista_y_nuevo_primario_confirma(red):
    red.iniciar("r1", "r2", "r3")             # r0 (primario de la vista 0) no arranca
    red.enviar_tx("r2")
    assert esperar(lambda: all(red.altura(r) == 1 for r in ("r1", "r2", "r3")), 15)
    for rid in ("r1", "r2", "r3"):
        est = red.clientes[rid].get("/consensus").json()
        assert est["view"] >= 1 and est["primary"] != "r0" and est["view_changes"] >= 1
    assert "upb_pbft_view_changes_total" in red.clientes["r1"].get("/metrics").text


def test_dos_replicas_caidas_no_hay_commit(red):
    red.iniciar("r0", "r1")
    red.enviar_tx("r0")
    time.sleep(3 * TIMEOUT_VISTA)
    assert red.altura("r0") == 0 and red.altura("r1") == 0
    assert not red.nodo("r0").blockchain.certificates


def test_primario_que_equivoca_por_la_red_no_produce_dos_bloques(red):
    red.iniciar("r1", "r2", "r3")             # r0 = primario bizantino controlado por la prueba
    red.enviar_tx("r1")
    bc1 = red.nodo("r1").blockchain
    assert esperar(lambda: all(len(red.nodo(r).blockchain.mempool) == 1
                               for r in ("r1", "r2", "r3")), 5)
    a = bc1.create_candidate_block()
    b = Block(header=BlockHeader(**{**a.header.__dict__, "timestamp": a.header.timestamp + 1}),
              transactions=a.transactions)

    def pp(bloque):
        m = sign_message({"type": PRE_PREPARE, "replica": "r0", "view": 0, "seq": 1,
                          "digest": bloque.hash}, red.wallets[0].private_key_hex)
        m["block"] = bloque.to_dict()
        return m
    p2p = red.nodo("r1").p2p
    orden = {"r1": (a, b), "r2": (b, a), "r3": (b, a)}
    for rid, (primero, segundo) in orden.items():
        puerto = red.puertos[red.ids.index(rid)]
        p2p.send_pbft("127.0.0.1", puerto, pp(primero))
        time.sleep(0.15)
        p2p.send_pbft("127.0.0.1", puerto, pp(segundo))
    assert esperar(lambda: all(any(x["event_type"] == "PBFT_EQUIVOCATION"
                                   for x in red.nodo(r).security_monitor.get_alerts())
                               for r in ("r1", "r2", "r3")), 5)
    # El cambio de vista re-propone B (prepared en r2 y r3); A nunca se confirma.
    assert esperar(lambda: all(red.altura(r) == 1 for r in ("r1", "r2", "r3")), 15)
    assert {red.nodo(r).blockchain.chain[1].hash for r in ("r1", "r2", "r3")} == {b.hash}


def test_modo_de_consenso_distinto_rechaza_el_handshake(red, tmp_path):
    red.iniciar("r0")
    pow_app = make_app(tmp_path, "pow_nodo", node_host="127.0.0.1",
                       node_advertise_host="127.0.0.1")
    with ClienteASGI(pow_app) as c:
        r = c.post("/network/peers", params={"host": "127.0.0.1", "port": red.puertos[0]})
        assert r.json()["connected"] is False
        assert c.get("/consensus").json()["mode"] == "pow"
        nodo_pow = pow_app.state.node
        ok = red.nodo("r0").p2p.connect_to_peer("127.0.0.1", nodo_pow.p2p.port)
        assert ok is False
        assert nodo_pow.p2p.get_network_stats()["active_peers"] == 0


def test_llave_de_replica_que_no_coincide_da_error_de_configuracion(tmp_path):
    from config import ConfigError
    red = RedPBFT(tmp_path / "a")
    otra = tmp_path / "otra.json"
    Wallet.generate().export(str(otra))
    with pytest.raises(ConfigError, match="PBFT_KEY_FILE"):
        make_app(tmp_path, "r1", consensus="pbft", pbft_replicas_file=str(red.lista),
                 pbft_key_file=str(otra))
    with pytest.raises(ConfigError, match="PBFT_REPLICAS_FILE"):
        make_app(tmp_path, "r1b", consensus="pbft",
                 pbft_replicas_file=str(tmp_path / "no_existe.json"))


def test_primario_que_pierde_los_commit_se_pone_al_dia_por_la_red(red, monkeypatch):
    """Regresión: el primario r0 pierde todos los COMMIT de la altura 1. Antes esperaba la
    sincronización periódica (~15 s) y lanzaba cambios de vista solitarios; ahora pide el
    certificado de commit (CERT-REQUEST) y se pone al día sin cambiar de vista."""
    p2p0 = red.nodo("r0").p2p
    # Este caso mide CERT_REPLY. Una descarga por lotes iniciada durante el saludo
    # también podría incorporar el bloque, pero no incrementaría el contador PBFT.
    monkeypatch.setattr(p2p0, "sync_with", lambda peer_address: False)
    entrega = p2p0.on_pbft_message

    def sin_commits(m):
        if isinstance(m, dict) and m.get("type") == "COMMIT" and m.get("seq") == 1:
            return                                   # mensaje perdido en la red
        entrega(m)
    p2p0.on_pbft_message = sin_commits
    red.iniciar(*red.ids)
    red.enviar_tx("r1")
    assert esperar(lambda: all(red.altura(r) == 1 for r in ("r1", "r2", "r3")), 10)
    inicio = time.time()
    assert esperar(lambda: red.altura("r0") == 1, 5), "r0 no se puso al día"
    assert time.time() - inicio < 3.0
    bc0 = red.nodo("r0").blockchain
    assert bc0.last_block.hash == red.nodo("r1").blockchain.last_block.hash
    assert bc0.check_certificate(bc0.last_block, bc0.certificates[1]) == (True, "OK")
    est = red.clientes["r0"].get("/consensus").json()
    assert est["view"] == 0 and not est["in_view_change"] and est["view_changes"] == 0
    assert est["caught_up_blocks"] == 1
    # Sigue siendo el primario: el siguiente bloque se confirma en las 4.
    red.enviar_tx("r2", 1)
    assert esperar(lambda: all(red.altura(r) == 2 for r in red.ids), 10)


def test_tx_que_quedo_solo_en_una_replica_aislada_se_confirma_al_volver_la_red(red):
    """Regresión (ensayo del despliegue): una TX admitida por una réplica que no es el primario
    mientras estaba aislada (o recargada de chain.db al reiniciar) quedaba para siempre en su
    mempool: el primario solo propone lo que tiene y nadie se la reenviaba. Ahora cada réplica
    reenvía su mempool al par que pasa a activo."""
    red.iniciar("r3")
    tx_id = red.enviar_tx("r3")
    assert [t.tx_id for t in red.nodo("r3").blockchain.mempool] == [tx_id]
    red.iniciar("r0", "r1", "r2")
    assert esperar(lambda: all(red.altura(r) == 1 for r in ("r0", "r1", "r2")), 10), \
        "la TX de r3 nunca llegó al primario"
    assert red.nodo("r0").blockchain.chain[1].transactions[0]["tx_id"] == tx_id
    assert esperar(lambda: red.altura("r3") == 1 and not red.nodo("r3").blockchain.mempool, 10)
