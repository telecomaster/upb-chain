"""Aceptación P1-10 del cliente HTTP con datos sintéticos y puertos de loopback."""

import asyncio
from contextlib import AsyncExitStack
import json
import socket

import httpx
import pytest
import uvicorn

from blockchain.consensus.pbft import sign_message
from blockchain.core.block import Block, BlockHeader, leaf_hash
from blockchain.core.transaction import Transaction, TransactionType
from blockchain.core.wallet import Wallet
from scripts.experiments.latencia_pbft import BenchmarkError, measure
from tests.helpers import make_app


def manifiesto(nombre, urls, direcciones, llaves, genesis_hash):
    return {
        "genesis_hash": genesis_hash,
        "transfer_network_id": f"upb-bench-{nombre}:pbft",
        "transfer_activation_height": 1,
        "p2p_tls": "off",
        "replicas": [
            {"id": f"{nombre}-{i}", "url": url, "address": p2p, "public_key": llave.public_key_hex}
            for i, (url, p2p, llave) in enumerate(zip(urls, direcciones, llaves, strict=True))
        ],
    }


class FaseSimulada:
    """Contesta con votos firmados y un certificado sintético de tres réplicas."""

    def __init__(self, nombre, puerto):
        self.llaves = [Wallet.generate() for _ in range(4)]
        self.genesis = Block.create_genesis().to_dict()
        self.manifiesto = manifiesto(
            nombre,
            [f"http://127.0.0.1:{puerto + i}" for i in range(4)],
            [f"127.0.0.1:{puerto + 10 + i}" for i in range(4)],
            self.llaves,
            self.genesis["hash"],
        )
        self.vista = 0
        self.bloques = [self.genesis]
        self.certificados = {}
        self.pruebas = {}

    def responder(self, request, replica):
        ruta = request.url.path
        replicas = self.manifiesto["replicas"]
        nodo = replica["id"]
        altura = len(self.bloques) - 1
        primario = replicas[self.vista % len(replicas)]["id"]
        if ruta == "/health":
            identidad = {k: v for k, v in self.manifiesto.items() if k != "replicas"}
            return {"status": "ok", "node_id": nodo, "height": altura, "consensus": "pbft",
                    "authority_key_loaded": False, **identidad}
        if ruta == "/consensus":
            return {"mode": "pbft", "replica_id": nodo, "is_replica": True, "view": self.vista,
                    "primary": primario, "in_view_change": False, "n": 4, "f": 1, "quorum": 3,
                    "last_committed_seq": altura, "replicas": [
                        {"id": r["id"], "address": r["address"], "public_key": r["public_key"],
                         "self": r["id"] == nodo, "primary": r["id"] == primario, "active": False}
                        for r in replicas]}
        if ruta == "/network":
            return {"node_id": nodo, "address": replica["address"], "total_peers": 3,
                    "active_peers": 3, "peers": [
                        {"node_id": r["id"], "host": "127.0.0.1",
                         "port": int(r["address"].split(":")[1]), "is_active": True, "height": altura}
                        for r in replicas if r["id"] != nodo]}
        if ruta == "/blocks/0":
            return self.genesis
        if ruta == "/openapi.json":
            return {"paths": {
                "/transactions": {"post": {}}, "/ai/analytics": {"get": {}},
                "/tx/{tx_id}/proof": {"get": {}}, "/blocks/{index}/certificate": {"get": {}},
            }}
        if ruta == "/transactions/pending":
            return {"transactions": []}
        if ruta == "/transactions" and request.method == "POST":
            assert nodo == primario
            return self.admitir(json.loads(request.content))
        if ruta == "/blocks":
            assert request.url.params["order"] == "asc"
            assert request.url.params["size"] == "1"
            pagina = int(request.url.params["page"])
            return {"blocks": self.bloques[pagina:pagina + 1], "total": len(self.bloques),
                    "page": pagina, "size": 1, "order": "asc"}
        if ruta.endswith("/proof"):
            return self.pruebas.get(ruta.split("/")[2], httpx.Response(404))
        if ruta.endswith("/certificate"):
            return self.certificados.get(int(ruta.split("/")[2]), httpx.Response(404))
        if ruta == "/ai/analytics":
            return {}
        raise AssertionError(f"ruta inesperada: {request.method} {ruta}")

    def admitir(self, cuerpo):
        assert "private_key_hex" not in cuerpo
        tx = Transaction(
            type=TransactionType(cuerpo["type"]), sender=cuerpo["sender"],
            recipient=cuerpo["recipient"], payload=cuerpo["payload"], timestamp=cuerpo["timestamp"],
            signature=cuerpo["signature"], fee=cuerpo["fee"], public_key=cuerpo["public_key"],
            nonce=cuerpo["nonce"],
        )
        assert tx.type == TransactionType.VOTE and tx.nonce == 1 and tx.fee == 0
        assert tx.verify_signature(tx.public_key)
        contenido = tx.to_dict()
        hoja = leaf_hash(contenido)
        altura = len(self.bloques)
        bloque = Block(BlockHeader(
            index=altura, timestamp=tx.timestamp, previous_hash=self.bloques[-1]["hash"],
            merkle_root=hoja, difficulty=0, node_id=self.manifiesto["replicas"][self.vista % 4]["id"],
        ), [contenido]).to_dict()
        self.bloques.append(bloque)
        self.pruebas[tx.tx_id] = {
            "tx_id": tx.tx_id, "block_index": altura, "block_hash": bloque["hash"],
            "merkle_root": hoja, "leaf": hoja, "proof": [],
        }
        campos = {"view": self.vista, "seq": altura, "digest": bloque["hash"]}
        self.certificados[altura] = {"index": altura, **campos, "commits": [
            sign_message({"type": "COMMIT", "replica": r["id"], **campos}, llave.private_key_hex)
            for r, llave in zip(self.manifiesto["replicas"][:3], self.llaves[:3], strict=True)
        ]}
        return {"status": "pending", "tx_id": tx.tx_id}


@pytest.fixture
def fases():
    return FaseSimulada("base", 21000), FaseSimulada("analitica", 22000)


def transporte(fases, solicitudes, transformar=lambda *args: args[-1]):
    destinos = {r["url"]: (fase, r) for fase in fases for r in fase.manifiesto["replicas"]}

    def responder(request):
        solicitudes.append(request)
        fase, replica = destinos[f"http://{request.url.netloc.decode()}"]
        visto = fase.responder(request, replica)
        valor = transformar(request, fase, replica, visto)
        return valor if isinstance(valor, httpx.Response) else httpx.Response(200, json=valor)

    return httpx.MockTransport(responder)


@pytest.mark.asyncio
@pytest.mark.parametrize("ruta,cambio", [
    ("/health", {"authority_key_loaded": 0}),
    ("/health", {"transfer_network_id": "upb-bench-ajena:pbft"}),
    ("/health", {"height": 1}),
    ("/health", httpx.Response(302, headers={"location": "http://127.0.0.1:1/health"})),
    ("/consensus", {"replica_id": "duplicada"}),
    ("/network", {"total_peers": 4}),
    ("/openapi.json", {"paths": {}}),
    ("/transactions/pending", {"transactions": [{"tx_id": "pendiente"}]}),
])
async def test_preflight_de_ambas_fases_antes_de_admitir(fases, ruta, cambio):
    solicitudes = []

    def alterar(request, fase, replica, valor):
        destino = fase.manifiesto["replicas"][0 if ruta == "/openapi.json" else 3]
        if fase is fases[1] and replica is destino and request.url.path == ruta:
            return cambio if isinstance(cambio, httpx.Response) else {**valor, **cambio}
        return valor

    with pytest.raises(BenchmarkError):
        await measure(*(f.manifiesto for f in fases), votes=1,
                      transport=transporte(fases, solicitudes, alterar))
    assert solicitudes
    assert all(r.method == "GET" and r.url.path != "/ai/analytics" for r in solicitudes)


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["http://localhost:22003", "http://192.0.2.3:22003",
                                  "http://127.0.0.1:22003/ruta"])
async def test_solo_origenes_http_de_loopback_literales(fases, host):
    fases[1].manifiesto["replicas"][3]["url"] = host
    solicitudes = []
    with pytest.raises(BenchmarkError):
        await measure(*(f.manifiesto for f in fases), transport=transporte(fases, solicitudes))
    assert not solicitudes


@pytest.mark.asyncio
@pytest.mark.parametrize("limites", [
    {"votes": 0}, {"votes": 999}, {"votes": True}, {"interval": 0.001}, {"drain": float("inf")},
])
async def test_rechaza_carga_fuera_de_presupuesto(fases, limites):
    solicitudes = []
    with pytest.raises(BenchmarkError):
        await measure(*(f.manifiesto for f in fases), **limites,
                      transport=transporte(fases, solicitudes))
    assert not solicitudes


@pytest.mark.asyncio
async def test_fases_equivalentes_con_pruebas_y_certificados(fases):
    solicitudes = []
    resultado = await measure(*(f.manifiesto for f in fases), votes=2, interval=0.5, drain=2,
                              transport=transporte(fases, solicitudes))
    assert resultado["completo"], resultado
    base, analitica = resultado["sin_analitica"], resultado["con_analitica"]
    assert base["lecturas_analitica"] == {} and sum(analitica["lecturas_analitica"].values()) == 4
    for fase in (base, analitica):
        assert fase["intentadas"] == fase["admitidas"] == fase["observadas"] == fase["certificadas"] == 2
    assert sum(r.method == "POST" for r in solicitudes) == 4
    assert sum(r.url.path.endswith("/proof") for r in solicitudes) >= 16
    assert sum(r.url.path.endswith("/certificate") for r in solicitudes) >= 4
    for f in fases:
        votos = [b["transactions"][0] for b in f.bloques[1:]]
        assert len({v["sender"] for v in votos}) == 2
    assert [b["transactions"][0]["payload"]["choice"] for b in fases[0].bloques[1:]] == [
        b["transactions"][0]["payload"]["choice"] for b in fases[1].bloques[1:]
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("divergencia", ["prueba", "certificado", "predecesor"])
async def test_no_certifica_un_voto_sin_evidencia_concordante(fases, divergencia):
    solicitudes = []
    if divergencia == "predecesor":
        # La réplica anuncia el génesis esperado, pero certifica una rama que parte de otro hash.
        fases[1].bloques[0] = {**fases[1].genesis, "hash": "0" * 64}

    def alterar(request, fase, replica, valor):
        if fase is fases[1] and isinstance(valor, dict):
            if (divergencia == "prueba" and request.url.path.endswith("/proof")
                    and replica is fase.manifiesto["replicas"][3]):
                return {**valor, "block_hash": "0" * 64}
            if divergencia == "certificado" and request.url.path.endswith("/certificate"):
                return {**valor, "commits": valor["commits"][:2]}
        return valor

    resultado = await measure(*(f.manifiesto for f in fases), votes=1, interval=0.5, drain=2,
                              transport=transporte(fases, solicitudes, alterar))
    assert not resultado["completo"]
    assert resultado["sin_analitica"]["certificadas"] == 1
    assert resultado["con_analitica"]["certificadas"] == 0

@pytest.mark.asyncio
@pytest.mark.parametrize("membresia_cambia", [False, True], ids=["nuevo-primario", "otra-llave"])
async def test_revalida_consenso_entre_fases(fases, membresia_cambia):
    base, analitica = fases
    solicitudes = []

    def cambiar(request, fase, replica, valor):
        if fase is base and request.method == "POST":
            analitica.vista = 1
        if (fase is analitica and analitica.vista == 1 and membresia_cambia
                and request.url.path == "/consensus" and replica is fase.manifiesto["replicas"][3]):
            valor["replicas"][1]["public_key"] = base.llaves[0].public_key_hex
        return valor

    resultado = await measure(base.manifiesto, analitica.manifiesto, votes=1,
                              transport=transporte(fases, solicitudes, cambiar))
    destinos = [str(r.url) for r in solicitudes if r.method == "POST"]
    esperado = [base.manifiesto["replicas"][0]["url"] + "/transactions"]
    if membresia_cambia:
        assert not resultado["completo"]
        assert "Conjunto PBFT inesperado" in resultado["motivo"]
    else:
        assert resultado["completo"]
        esperado.append(analitica.manifiesto["replicas"][1]["url"] + "/transactions")
    assert destinos == esperado


@pytest.mark.asyncio
async def test_vuelve_a_comprobar_pendientes_antes_de_escribir(fases):
    solicitudes = []
    veces = 0

    def alterar(request, fase, replica, valor):
        nonlocal veces
        if (fase is fases[0] and replica is fase.manifiesto["replicas"][3]
                and request.url.path == "/transactions/pending"):
            veces += 1
            if veces == 2:
                return {"transactions": [{"tx_id": "pendiente"}]}
        return valor

    with pytest.raises(BenchmarkError):
        await measure(*(f.manifiesto for f in fases), votes=1,
                      transport=transporte(fases, solicitudes, alterar))
    assert veces == 2
    assert all(r.method == "GET" and r.url.path != "/ai/analytics" for r in solicitudes)


@pytest.mark.asyncio
@pytest.mark.parametrize("ambigua", [False, True], ids=["429", "timeout"])
async def test_detiene_admisiones_sin_repetir_un_post_fallido(fases, monkeypatch, ambigua):
    solicitudes = []
    admision_original = fases[0].admitir

    def fallar_admision(cuerpo):
        if ambigua:
            admision_original(cuerpo)
            raise httpx.ReadTimeout("respuesta perdida en transporte simulado")
        return httpx.Response(429)

    monkeypatch.setattr(fases[0], "admitir", fallar_admision)
    resultado = await measure(*(f.manifiesto for f in fases), votes=3, interval=0.5, drain=2,
                              transport=transporte(fases, solicitudes))
    assert not resultado["completo"] and "con_analitica" not in resultado
    fase = resultado["sin_analitica"]
    assert fase["intentadas"] == 1 and fase["omitidas"] == 2
    assert fase["admitidas"] == 0
    assert fase["ambiguas"] == int(ambigua) and fase["rechazadas"] == int(not ambigua)
    assert sum(r.method == "POST" for r in solicitudes) == 1
    assert all(r.url.path != "/ai/analytics" for r in solicitudes)


async def iniciar_fase_real(pila, tmp_path, nombre, servidores):
    sockets_http = []
    sockets_p2p = []
    for grupo in (sockets_http, sockets_p2p):
        for _ in range(4):
            escucha = pila.enter_context(socket.socket())
            escucha.bind(("127.0.0.1", 0))
            grupo.append(escucha)
    urls = [f"http://127.0.0.1:{s.getsockname()[1]}" for s in sockets_http]
    puertos_p2p = [s.getsockname()[1] for s in sockets_p2p]
    direcciones = [f"127.0.0.1:{p}" for p in puertos_p2p]
    llaves = [Wallet.generate() for _ in range(4)]
    fase = manifiesto(nombre, urls, direcciones, llaves, "")
    carpeta = tmp_path / nombre
    carpeta.mkdir()
    lista = carpeta / "replicas.json"
    lista.write_text(json.dumps({"replicas": [
        {k: r[k] for k in ("id", "address", "public_key")} for r in fase["replicas"]
    ]}), encoding="utf-8")

    apps = []
    for replica, llave, puerto in zip(fase["replicas"], llaves, puertos_p2p, strict=True):
        archivo = carpeta / f"{replica['id']}-llave.json"
        llave.export(str(archivo))
        app = make_app(
            carpeta, replica["id"], consensus="pbft",
            chain_id=f"upb-bench-{nombre}", transfer_activation_height=1, p2p_tls="off",
            node_host="127.0.0.1", node_advertise_host="127.0.0.1", node_port=puerto,
            pbft_replicas_file=str(lista), pbft_key_file=str(archivo), pbft_batch_interval=0.05,
        )
        pila.callback(app.state.node.blockchain.close)
        apps.append(app)
    fase["genesis_hash"] = apps[0].state.node.blockchain.chain[0].hash
    for escucha_p2p in sockets_p2p:
        escucha_p2p.close()
    for app, escucha_http in zip(apps, sockets_http, strict=True):
        await pila.enter_async_context(app.router.lifespan_context(app))
        servidor = uvicorn.Server(uvicorn.Config(
            app, lifespan="off", log_level="error", access_log=False, timeout_graceful_shutdown=2,
        ))
        tarea = asyncio.create_task(servidor.serve(sockets=[escucha_http]))
        servidores.append((servidor, tarea))
    return fase


async def esperar_redes(servidores, fases):
    async with asyncio.timeout(12):
        while not all(servidor.started for servidor, _ in servidores):
            await asyncio.sleep(0.05)
        async with httpx.AsyncClient(timeout=1, trust_env=False) as cliente:
            urls = [r["url"] for f in fases for r in f["replicas"]]
            while True:
                estados = await asyncio.gather(*(cliente.get(f"{url}/network") for url in urls))
                if all(e.status_code == 200 and e.json()["active_peers"] == 3
                       and all(p["node_id"] for p in e.json()["peers"]) for e in estados):
                    return
                await asyncio.sleep(0.05)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_dos_fases_http_reales_en_redes_pbft_loopback(tmp_path):
    async with AsyncExitStack() as pila:
        servidores = []
        try:
            fases = [await iniciar_fase_real(pila, tmp_path, nombre, servidores)
                     for nombre in ("base", "analitica")]
            await esperar_redes(servidores, fases)
            resultado = await measure(*fases, votes=2, interval=0.5, drain=5)
        finally:
            for servidor, _ in servidores:
                servidor.should_exit = True
            await asyncio.wait_for(asyncio.gather(*(tarea for _, tarea in servidores)), timeout=6)

    assert resultado["completo"], resultado
    base, analitica = resultado["sin_analitica"], resultado["con_analitica"]
    assert base["certificadas"] == analitica["certificadas"] == 2
    assert base["lecturas_analitica"] == {} and sum(analitica["lecturas_analitica"].values()) == 4
