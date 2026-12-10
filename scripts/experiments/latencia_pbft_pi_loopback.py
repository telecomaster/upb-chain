"""Mide dos fases PBFT desechables con cuatro procesos de una misma Pi (Linux)."""

import asyncio
from contextlib import ExitStack, closing
import json
from pathlib import Path
import platform
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory

import httpx

RAIZ = Path(__file__).resolve().parents[2]
if __package__ in (None, ""):
    if len(sys.argv) == 2:
        RAIZ = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(RAIZ))

from blockchain.core.block import GENESIS_HASH
from blockchain.core.wallet import Wallet
from scripts.experiments.latencia_pbft import BenchmarkError, measure

VOTOS = 32
INTERVALO_S = 2
DRENAJE_S = 10
PRESUPUESTO_P95_MS = 2500


def preparar(pila, destino, nombre):
    destino.mkdir(mode=0o700)
    dominio = f"upb-bench-{nombre}"
    replicas = []
    escuchas = []
    for numero in range(4):
        rid = f"{nombre}-{numero + 1}"
        llave = Wallet.generate()
        llave.export(str(destino / f"{rid}.json"))
        http, p2p = [pila.enter_context(closing(socket.socket())) for _ in range(2)]
        for escucha in (http, p2p):
            escucha.bind(("127.0.0.1", 0))
        replicas.append({
            "id": rid,
            "public_key": llave.public_key_hex,
            "url": f"http://127.0.0.1:{http.getsockname()[1]}",
            "address": f"127.0.0.1:{p2p.getsockname()[1]}",
        })
        escuchas.append((http, p2p))
    (destino / "replicas.json").write_text(json.dumps({"replicas": [
        {campo: replica[campo] for campo in ("id", "public_key", "address")}
        for replica in replicas
    ]}), encoding="utf-8")
    manifiesto = {
        "genesis_hash": GENESIS_HASH, "transfer_network_id": f"{dominio}:pbft",
        "transfer_activation_height": 1, "p2p_tls": "off", "replicas": replicas,
    }
    return manifiesto, escuchas


async def arrancar(pila, destino, manifiesto, escuchas):
    procesos = []
    dominio = manifiesto["transfer_network_id"].removesuffix(":pbft")
    for replica, (http, p2p) in zip(manifiesto["replicas"], escuchas, strict=True):
        rid = replica["id"]
        entorno = {
            "PYTHONPATH": str(RAIZ), "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
            "NODE_ID": rid, "NODE_HOST": "127.0.0.1", "NODE_ADVERTISE_HOST": "127.0.0.1",
            "NODE_PORT": str(p2p.getsockname()[1]), "DATA_DIR": str(destino / rid),
            "CHAIN_ID": dominio, "TRANSFER_ACTIVATION_HEIGHT": "1", "CONSENSUS": "pbft",
            "PBFT_REPLICAS_FILE": str(destino / "replicas.json"),
            "PBFT_KEY_FILE": str(destino / f"{rid}.json"), "P2P_TLS": "off",
            "ANCHOR_INTERVAL": "0", "FEDERATED_AI": "off", "WEB_PROFILE": "local",
        }
        p2p.close()
        proceso = subprocess.Popen(
            [sys.executable, "-B", "-m", "uvicorn", "api.app:app", "--fd", str(http.fileno()),
             "--log-level", "error", "--no-access-log", "--timeout-graceful-shutdown", "2"],
            cwd=destino, env=entorno, pass_fds=(http.fileno(),), stdout=sys.stderr,
        )
        procesos.append(proceso)
        pila.callback(detener, proceso)
        http.close()
    async with asyncio.timeout(20):
        async with httpx.AsyncClient(timeout=1, trust_env=False) as cliente:
            while True:
                if any(proceso.poll() is not None for proceso in procesos):
                    raise BenchmarkError("Una réplica terminó durante el arranque")
                try:
                    respuestas = await asyncio.gather(*(
                        cliente.get(replica["url"] + "/network") for replica in manifiesto["replicas"]
                    ))
                    if all(r.status_code == 200 and r.json()["active_peers"] == 3 for r in respuestas):
                        return
                except httpx.TransportError:
                    pass
                await asyncio.sleep(0.1)


def detener(proceso):
    if proceso.poll() is None:
        proceso.terminate()
        try:
            proceso.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proceso.kill()
            proceso.wait()


async def ejecutar():
    with TemporaryDirectory(prefix="upb-bench-47-") as temporal, ExitStack() as sockets, ExitStack() as procesos:
        raiz = Path(temporal)
        base, sockets_base = preparar(sockets, raiz / "base", "base")
        analitica, sockets_analitica = preparar(sockets, raiz / "analitica", "analitica")
        await arrancar(procesos, raiz / "base", base, sockets_base)

        async def recambio():
            procesos.close()
            try:
                await arrancar(procesos, raiz / "analitica", analitica, sockets_analitica)
            except TimeoutError as error:
                raise BenchmarkError("La segunda red no quedó lista") from error

        informe = await measure(base, analitica, votes=VOTOS, interval=INTERVALO_S,
                                drain=DRENAJE_S, between_phases=recambio)
    informe.update({
        "topologia": "cuatro procesos por fase, una máquina, HTTP y P2P en loopback, sin mTLS",
        "arquitectura": platform.machine(), "python": platform.python_version(),
        "presupuesto_p95_ms": PRESUPUESTO_P95_MS,
    })
    informe["cumple_presupuesto"] = informe["completo"] and all(
        informe[fase]["latencia_ms"]["p95"] <= PRESUPUESTO_P95_MS
        for fase in ("sin_analitica", "con_analitica")
    )
    return informe


if __name__ == "__main__":
    if not sys.platform.startswith("linux"):
        sys.exit("El ensayo de cuatro procesos requiere Linux")
    resultado = asyncio.run(ejecutar())
    print(json.dumps(resultado, indent=2, ensure_ascii=False))
    sys.exit(0 if resultado["cumple_presupuesto"] else 1)
