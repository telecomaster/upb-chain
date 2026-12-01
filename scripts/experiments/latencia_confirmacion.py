"""Mide la primera confirmación PoW por la API local, con y sin consultas de analítica.

Cada fase usa los mismos lotes de votos firmados en una cadena temporal nueva. HTTP se
ejecuta en el mismo proceso por ASGI y el transporte P2P queda detenido. La latencia
incluye la admisión, la espera del lote, el minado y la lectura de la prueba Merkle.
La lectura se cronometra al recibir la respuesta. Las pruebas se verifican después.

Uso: python scripts/experiments/latencia_confirmacion.py --bloques 8 --tx-por-bloque 8
"""
import argparse
import asyncio
from collections import Counter
from contextlib import chdir, contextmanager
import json
import logging
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
from time import perf_counter

import httpx

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

from blockchain.core.transaction import Transaction, TransactionType  # noqa: E402
from blockchain.core.wallet import Wallet  # noqa: E402
from config import Settings, build_settings  # noqa: E402
from scripts.verificar_prueba import fallos_de_bloque, fallos_de_inclusion  # noqa: E402

MAX_BLOQUES = 32
MAX_TX_POR_BLOQUE = 32
MAX_TX_POR_FASE = 128
LIMITE_SEGUNDOS = 25
DIFICULTAD_INICIAL = 6
CONSULTAS_POR_BLOQUE = 2


class ConfirmacionInvalida(RuntimeError):
    """La evidencia de una confirmación PoW no pasó la verificación."""

    def __init__(self):
        super().__init__("Evidencia de confirmación PoW inválida")


@contextmanager
def _entorno_temporal(directorio):
    """Aísla también la app global que se crea al importar api.app."""
    campos = {campo.upper() for campo in Settings.model_fields}
    guardadas = {nombre: valor for nombre, valor in os.environ.items()
                 if nombre.upper() in campos}
    for nombre in guardadas:
        del os.environ[nombre]
    try:
        with chdir(directorio):
            yield
    finally:
        os.environ.update(guardadas)


def _votos(bloques, tx_por_bloque):
    votantes = [Wallet.generate() for _ in range(tx_por_bloque)]
    lotes = []
    for altura in range(1, bloques + 1):
        lote = []
        for votante in votantes:
            tx = Transaction(
                type=TransactionType.VOTE,
                sender=votante.address,
                recipient="VOTACION",
                payload={"election_id": f"latencia-{altura}", "choice": "A"},
                nonce=altura,
            )
            tx.sign(votante.private_key_hex)
            lote.append(tx.to_dict())
        lotes.append(lote)
    return lotes


def _json_ok(respuesta):
    if respuesta.status_code != 200:
        metodo = respuesta.request.method
        ruta = respuesta.request.url.path
        raise RuntimeError(f"{metodo} {ruta}: HTTP {respuesta.status_code}")
    return respuesta.json()


async def _confirmar_lote(cliente, lote, altura):
    envios = {}
    for tx in lote:
        inicio = perf_counter()
        admision = _json_ok(await cliente.post("/transactions", json=tx))
        if admision["status"] != "pending" or admision["tx_id"] != tx["tx_id"]:
            raise RuntimeError(f"Admisión inesperada para la transacción {tx['tx_id']}")
        envios[tx["tx_id"]] = inicio

    minado = await cliente.post("/blocks/mine")
    if minado.status_code != 200:
        raise RuntimeError(f"POST /blocks/mine: HTTP {minado.status_code}")
    lecturas = []
    for tx_id, inicio in envios.items():
        respuesta = await cliente.get(f"/tx/{tx_id}/proof")
        lecturas.append((tx_id, respuesta, (perf_counter() - inicio) * 1000))

    try:
        bloque = minado.json()["block"]
        indice = bloque["header"]["index"]
        transacciones = bloque["transactions"]
        incluidas = {tx["tx_id"]: tx for tx in transacciones}
        if (type(indice) is not int or indice != altura
                or len(incluidas) != len(transacciones)
                or any(incluidas.get(tx["tx_id"]) != tx for tx in lote)
                or fallos_de_bloque(bloque)):
            raise ConfirmacionInvalida()
        for tx_id, respuesta, _ in lecturas:
            if respuesta.status_code != 200:
                raise ConfirmacionInvalida()
            prueba = respuesta.json()
            if (prueba["tx_id"] != tx_id or type(prueba["block_index"]) is not int
                    or prueba["block_index"] != altura or prueba["block_hash"] != bloque["hash"]
                    or not isinstance(prueba["proof"], list)
                    or fallos_de_inclusion(prueba, bloque, incluidas[tx_id])):
                raise ConfirmacionInvalida()
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ConfirmacionInvalida() from None
    return [latencia for _, _, latencia in lecturas]


async def _medir_fase(app, lotes, con_analitica):
    latencias = []
    estados = Counter()
    fallo = None
    transporte = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    try:
        async with httpx.AsyncClient(transport=transporte, base_url="http://localhost") as cliente:
            _json_ok(await cliente.get("/health"))
            for altura, lote in enumerate(lotes, start=1):
                async with asyncio.TaskGroup() as grupo:
                    confirmaciones = grupo.create_task(_confirmar_lote(cliente, lote, altura))
                    consultas = [
                        grupo.create_task(cliente.get("/ai/analytics"))
                        for _ in range(CONSULTAS_POR_BLOQUE if con_analitica else 0)
                    ]
                latencias.extend(confirmaciones.result())
                for consulta in consultas:
                    codigo = consulta.result().status_code
                    if codigo not in (200, 503):
                        raise RuntimeError(f"GET /ai/analytics: HTTP {codigo}")
                    estados[str(codigo)] += 1
    except* ConfirmacionInvalida as errores:
        fallo = errores.exceptions[0]
    finally:
        app.state.node.mining_stop.set()
        app.state.node.blockchain.close()

    # Python 3.11.2 vuelve a agrupar el error si se lanza dentro de except*.
    if fallo is not None:
        raise fallo
    ordenadas = sorted(latencias)
    p95 = ordenadas[math.ceil(0.95 * len(ordenadas)) - 1]
    return {
        "confirmadas": len(latencias),
        "latencia_ms": {"mediana": round(statistics.median(latencias), 3),
                        "p95": round(p95, 3)},
        "consultas_analitica": dict(estados),
    }


async def _medir(bloques, tx_por_bloque, directorio):
    api_cargada = "api.app" in sys.modules
    from api.app import app, create_app

    if not api_cargada:
        app.state.node.blockchain.close()
    lotes = _votos(bloques, tx_por_bloque)
    resultado = {
        "parametros": {
            "bloques_por_fase": bloques,
            "tx_por_bloque": tx_por_bloque,
            "dificultad_inicial_bits": DIFICULTAD_INICIAL,
            "consultas_analitica_por_bloque": CONSULTAS_POR_BLOQUE,
            "limite_segundos": LIMITE_SEGUNDOS,
        }
    }
    async with asyncio.timeout(LIMITE_SEGUNDOS):
        for fase in ("sin_analitica", "con_analitica"):
            settings = build_settings(
                False,
                data_dir=str(directorio / fase),
                authority_key_file=str(directorio / "autoridad-no-configurada.json"),
                node_id=fase,
                node_host="127.0.0.1",
                node_port=0,
                peers=[],
                consensus="pow",
                mining_difficulty=DIFICULTAD_INICIAL,
                log_level="WARNING",
            )
            resultado[fase] = await _medir_fase(create_app(settings), lotes, fase == "con_analitica")
    return resultado


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bloques", type=int, default=8, metavar=f"1..{MAX_BLOQUES}")
    parser.add_argument("--tx-por-bloque", type=int, default=8, metavar=f"1..{MAX_TX_POR_BLOQUE}")
    args = parser.parse_args()
    if not 1 <= args.bloques <= MAX_BLOQUES:
        parser.error(f"--bloques debe estar entre 1 y {MAX_BLOQUES}")
    if not 1 <= args.tx_por_bloque <= MAX_TX_POR_BLOQUE:
        parser.error(f"--tx-por-bloque debe estar entre 1 y {MAX_TX_POR_BLOQUE}")
    if args.bloques * args.tx_por_bloque > MAX_TX_POR_FASE:
        parser.error(f"el máximo por fase es de {MAX_TX_POR_FASE} transacciones")

    logging.basicConfig(level=logging.WARNING)
    with tempfile.TemporaryDirectory(prefix="upb-latencia-") as ruta:
        directorio = Path(ruta)
        with _entorno_temporal(directorio):
            try:
                resultado = asyncio.run(_medir(args.bloques, args.tx_por_bloque, directorio))
            except TimeoutError:
                parser.exit(1, f"Tiempo máximo de medición superado ({LIMITE_SEGUNDOS} s)\n")
            except ConfirmacionInvalida as error:
                parser.exit(1, f"{error}\n")
    print(json.dumps(resultado))


if __name__ == "__main__":
    main()
