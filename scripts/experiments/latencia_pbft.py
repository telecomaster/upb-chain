"""Compara confirmación PBFT con y sin analítica, en dos redes desechables con acceso HTTP por loopback.

Uso: python scripts/experiments/latencia_pbft.py base.json analitica.json --votes 2
Cada JSON contiene genesis_hash, transfer_network_id (upb-bench-<fase>:pbft),
transfer_activation_height (entero), p2p_tls ("on" u "off") y replicas. Indicar
cuatro réplicas en el orden PBFT, cada una con id, url (http://127.0.0.1:puerto),
address (127.0.0.1:puerto P2P) y public_key (hexadecimal). Con el campo opcional
p2p_address_scope="private-lan", address también admite una IPv4 privada RFC 1918
y su puerto anunciado. Cada url sigue apuntando al puerto HTTP local reenviado
a esa réplica; la dirección P2P solo sirve para cotejar la topología. Preparar directorios
de datos, identidades, llaves, dominios y puertos exclusivos para cada red.
Con --secuencial, iniciar solo la red sin analítica y hacer el recambio al aviso.

La latencia en milisegundos incluye la admisión y el sondeo hasta recibir las cuatro
pruebas de inclusión. La métrica certificada exige además el cuórum PBFT válido.
Cada fase admite de 1 a 32 votos a intervalos de 0,5 a 2 segundos. Por ejemplo,
--votes 32 --interval 2 programa 62 segundos entre el primer y el último voto.
duracion_s mide el tiempo efectivo desde el inicio de la carga hasta el fin de
la observación, incluido el drenaje utilizado. No incluye la preparación previa.
La salida JSON agrega conteos y mediana/p95 por fase sin incluir el manifiesto.
"""
import argparse
import asyncio
from collections import Counter
from contextlib import AsyncExitStack
from ipaddress import IPv4Address, IPv4Network
import json
import math
from pathlib import Path
import re
import statistics
import sys
from time import perf_counter

import httpx

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from blockchain.core.merkle import MerkleTree, leaf_hash
from blockchain.core.transaction import Transaction, TransactionType
from blockchain.core.wallet import Wallet
from scripts.verificar_prueba import verificar, verificar_certificado

REPLICAS = 4
MAX_VOTOS = 32
LECTURAS_BASE = 400
LECTURAS_POR_VOTO = 50
MAX_RONDAS_PRUEBAS = 2
MAX_CUERPO = 2 * 1024 * 1024
MAX_MANIFIESTO = 32 * 1024
LIMITE_HTTP = 1.0
LIMITE_PREFLIGHT = 5.0
SONDEO = 0.5
MOTIVO_CORTE = "Corte solicitado"


class BenchmarkError(RuntimeError):
    """La configuración o una comprobación del ensayo no coincide con lo esperado."""


class _CorteSolicitado(BenchmarkError):
    """El operador pidió concluir el ensayo."""


def _exigir(condicion, mensaje):
    if not condicion:
        raise BenchmarkError(mensaje)


def _igual(real, esperado):
    return type(real) is type(esperado) and real == esperado


def _campos(datos, mensaje, **esperados):
    _exigir(all(_igual(datos.get(k), v) for k, v in esperados.items()), mensaje)


_REDES_PRIVADAS = tuple(IPv4Network(red) for red in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def _extremo(valor, prefijo, *, permitir_lan=False):
    patron = re.escape(prefijo) + r"([0-9.]+):([1-9][0-9]{0,4})"
    resultado = re.fullmatch(patron, valor) if isinstance(valor, str) else None
    _exigir(resultado and int(resultado[2]) <= 65535, "Se requiere una dirección IPv4 y un puerto explícitos")
    try:
        ip = IPv4Address(resultado[1])
    except ValueError:
        raise BenchmarkError("Dirección IPv4 inválida") from None
    if resultado[1] != "127.0.0.1":
        _exigir(permitir_lan and any(ip in red for red in _REDES_PRIVADAS),
                "Dirección fuera del alcance del manifiesto")
    return str(ip), int(resultado[2])


def _normalizar(manifiesto):
    _exigir(isinstance(manifiesto, dict), "Manifiesto inválido")
    genesis = manifiesto.get("genesis_hash")
    _exigir(isinstance(genesis, str) and re.fullmatch(r"[a-f0-9]{64}", genesis), "Génesis inválido")
    dominio = manifiesto.get("transfer_network_id")
    _exigir(isinstance(dominio, str) and re.fullmatch(r"upb-bench-[a-z0-9-]{1,40}:pbft", dominio),
            "Dominio del ensayo inválido")
    altura = manifiesto.get("transfer_activation_height")
    _exigir(type(altura) is int and altura >= 0, "Activación inválida")
    tls = manifiesto.get("p2p_tls")
    _exigir(tls in ("off", "on"), "Política TLS inválida")
    replicas = manifiesto.get("replicas")
    _exigir(isinstance(replicas, list) and len(replicas) == REPLICAS,
            "Se requieren cuatro réplicas")
    alcance = manifiesto.get("p2p_address_scope", "loopback")
    _exigir(alcance in ("loopback", "private-lan"), "Alcance de direcciones P2P inválido")
    extremos = set()
    ids = set()
    llaves = set()
    copia = []
    for replica in replicas:
        _exigir(isinstance(replica, dict), "Réplica inválida")
        api = _extremo(replica.get("url"), "http://")
        p2p = _extremo(replica.get("address"), "", permitir_lan=alcance == "private-lan")
        rid = replica.get("id")
        pk = replica.get("public_key")
        _exigir(isinstance(rid, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", rid), "ID inválido")
        _exigir(isinstance(pk, str) and re.fullmatch(r"(?:[a-fA-F0-9]{2}){1,256}", pk),
                "Llave PBFT inválida")
        _exigir(api != p2p and not {api, p2p} & extremos and rid not in ids
                and pk.lower() not in llaves, "Réplica, llave o dirección repetida")
        extremos.update((api, p2p))
        ids.add(rid)
        llaves.add(pk.lower())
        copia.append({k: replica[k] for k in ("id", "url", "address", "public_key")})
    datos = {"genesis_hash": genesis, "transfer_network_id": dominio,
             "transfer_activation_height": altura, "p2p_tls": tls, "replicas": copia}
    return datos, extremos, ids, llaves


class _HTTP:
    """Cliente con plazo total por consulta y límite de lecturas por fase."""

    def __init__(self, cliente, antes_de_leer=None, *, max_lecturas=LECTURAS_BASE):
        self.cliente = cliente
        self.antes_de_leer = antes_de_leer
        self.max_lecturas = max_lecturas
        self.lecturas = 0

    async def pedir(self, replica, ruta, *, tx=None, estados=(200,), sin_cuerpo=False):
        metodo = "GET" if tx is None else "POST"
        if metodo == "GET":
            if self.antes_de_leer is not None:
                self.antes_de_leer()
            _exigir(self.lecturas < self.max_lecturas, "Presupuesto de lecturas agotado")
            self.lecturas += 1
        # No propagar el origen, la carga ni la respuesta cruda a la salida.
        try:
            async with asyncio.timeout(LIMITE_HTTP):
                async with self.cliente.stream(metodo, replica["url"] + ruta, json=tx) as respuesta:
                    status = respuesta.status_code
                    if status not in estados or status != 200 or sin_cuerpo:
                        return status, None
                    _exigir(respuesta.headers.get("content-encoding", "identity") == "identity",
                            "Codificación de respuesta inesperada")
                    cuerpo = bytearray()
                    async for trozo in respuesta.aiter_bytes(chunk_size=64 * 1024):
                        _exigir(len(cuerpo) + len(trozo) <= MAX_CUERPO, "Respuesta JSON demasiado grande")
                        cuerpo.extend(trozo)
                    datos = json.loads(cuerpo)
                    _exigir(isinstance(datos, dict), "Respuesta JSON inválida")
                    return status, datos
        except (httpx.RequestError, TimeoutError):
            return None, None
        except (ValueError, UnicodeError):
            raise BenchmarkError("Respuesta JSON inválida") from None

    async def get(self, replica, ruta):
        estado, datos = await self.pedir(replica, ruta)
        _exigir(estado == 200, f"Falló GET {ruta.split('?')[0]}")
        return datos


def _salud(datos, manifiesto, replica):
    _campos(datos, "Salud o identidad inesperada", status="ok", node_id=replica["id"],
            genesis_hash=manifiesto["genesis_hash"], transfer_network_id=manifiesto["transfer_network_id"],
            transfer_activation_height=manifiesto["transfer_activation_height"],
            consensus="pbft", p2p_tls=manifiesto["p2p_tls"], authority_key_loaded=False)
    altura = datos.get("height")
    _exigir(type(altura) is int and altura >= 0, "Altura inválida")
    return altura


def _consenso(datos, replicas, actual):
    _campos(datos, "Réplica PBFT inesperada", mode="pbft", is_replica=True, replica_id=actual["id"],
            last_committed_seq=0, n=REPLICAS, f=1, quorum=3, in_view_change=False)
    vista = datos.get("view")
    _exigir(type(vista) is int and vista >= 0, "Vista PBFT inválida")
    # El conjunto PBFT ordena el primario por el número de vista.
    primario = replicas[vista % REPLICAS]["id"]
    _exigir(datos.get("primary") == primario, "Primario PBFT inesperado")
    reales = datos.get("replicas")
    _exigir(isinstance(reales, list) and len(reales) == REPLICAS,
            "Conjunto PBFT inesperado")
    for real, esperada in zip(reales, replicas):
        _exigir(isinstance(real, dict), "Réplica PBFT inválida")
        rid = esperada["id"]
        _campos(real, "Conjunto PBFT inesperado", id=rid, address=esperada["address"],
                public_key=esperada["public_key"], self=rid == actual["id"],
                primary=rid == primario)
    return vista


def _red(datos, replicas, actual):
    _campos(datos, "Topología de red inesperada", node_id=actual["id"], address=actual["address"],
            active_peers=REPLICAS - 1, total_peers=REPLICAS - 1)
    pares = datos.get("peers")
    _exigir(isinstance(pares, list) and len(pares) == REPLICAS - 1, "Pares inesperados")
    esperados = {r["id"]: r["address"] for r in replicas if r != actual}
    for par in pares:
        _exigir(isinstance(par, dict) and isinstance(par.get("node_id"), str),
                "Par inválido")
        direccion = esperados.pop(par["node_id"], None)
        _exigir(direccion is not None and par.get("is_active") is True
                and type(par.get("port")) is int
                and f"{par.get('host')}:{par['port']}" == direccion, "Par inactivo o ajeno al ensayo")


async def _limpia(http, manifiesto, replica):
    salud = await http.get(replica, "/health")
    _exigir(_salud(salud, manifiesto, replica) == 0, "La red ya contiene bloques confirmados")
    pendientes = await http.get(replica, "/transactions/pending")
    _exigir(pendientes.get("transactions") == [], "La red ya contiene transacciones pendientes")


async def _preflight(http, manifiesto):
    replicas = manifiesto["replicas"]
    vistas = set()
    for replica in replicas:
        await _limpia(http, manifiesto, replica)
        vistas.add(_consenso(await http.get(replica, "/consensus"), replicas, replica))
        _red(await http.get(replica, "/network"), replicas, replica)
        genesis = await http.get(replica, "/blocks/0")
        _exigir(isinstance(genesis.get("header"), dict), "Bloque génesis inválido")
        _campos(genesis, "Bloque génesis inesperado", hash=manifiesto["genesis_hash"])
        _campos(genesis["header"], "Bloque génesis inesperado", index=0)
    _exigir(len(vistas) == 1, "Las réplicas discrepan sobre la vista inicial")
    primario = replicas[vistas.pop() % REPLICAS]
    rutas = (await http.get(primario, "/openapi.json")).get("paths")
    requeridas = {"/transactions": "post", "/ai/analytics": "get",
                  "/tx/{tx_id}/proof": "get", "/blocks/{index}/certificate": "get"}
    _exigir(isinstance(rutas, dict) and all(
        isinstance(rutas.get(ruta), dict) and metodo in rutas[ruta]
        for ruta, metodo in requeridas.items()
    ), "Perfil HTTP sin rutas necesarias para el ensayo")
    return primario


def _votos(cantidad):
    votos = []
    for _ in range(cantidad):
        votante = Wallet.generate()
        tx = Transaction(type=TransactionType.VOTE, sender=votante.address, recipient="VOTACION",
                         payload={"election_id": "upb-bench-latencia", "choice": "A"}, nonce=1)
        tx.sign(votante.private_key_hex)
        votos.append(tx.to_dict())
    return votos


def _latencias(valores):
    if not valores:
        return {"mediana": None, "p95": None}
    orden = sorted(valores)
    return {"mediana": round(statistics.median(orden), 3),
            "p95": round(orden[math.ceil(0.95 * len(orden)) - 1], 3)}


async def _prueba(http, replica, tx_id):
    estado, prueba = await http.pedir(replica, f"/tx/{tx_id}/proof", estados=(200, 404))
    llegada = perf_counter()
    _exigir(estado in (200, 404), "No se pudo leer una prueba Merkle")
    return llegada, prueba


async def _consultar_replicas(consulta, replicas):
    fallo = None
    try:
        async with asyncio.TaskGroup() as grupo:
            tareas = [grupo.create_task(consulta(replica)) for replica in replicas]
    except* BenchmarkError as errores:
        fallo = errores.exceptions[0]
    # Python 3.11.2 vuelve a agrupar el error si se lanza dentro de except*.
    if fallo is not None:
        raise fallo
    return [tarea.result() for tarea in tareas]


async def _confirmar(http, replicas, tx_id, bloque, arbol, posicion, llegadas):
    indice = bloque["header"]["index"]
    faltantes = [replica for replica in replicas if replica["id"] not in llegadas]
    respuestas = await _consultar_replicas(lambda replica: _prueba(http, replica, tx_id), faltantes)
    # La respuesta no informa el índice de la hoja. Derivar su camino del bloque.
    hoja = arbol.leaves[posicion]
    camino = arbol.proof(posicion)
    for replica, (llegada, prueba) in zip(faltantes, respuestas, strict=True):
        if prueba is None:
            continue
        try:
            _campos(prueba, "Prueba para otra transacción o bloque", tx_id=tx_id, block_index=indice)
            _campos(prueba, "Prueba Merkle no corresponde a la posición",
                    leaf=hoja, proof=camino)
            _exigir(not verificar(prueba, bloque, pbft=True), "Prueba Merkle inválida")
        except (KeyError, TypeError, ValueError):
            raise BenchmarkError("Prueba Merkle inválida") from None
        llegadas[replica["id"]] = llegada
    if len(llegadas) == len(replicas):
        return max(llegadas.values())
    return None


async def _certificado(http, primario, bloque, replicas):
    altura = bloque["header"]["index"]
    estado, cert = await http.pedir(primario, f"/blocks/{altura}/certificate", estados=(200, 404))
    if estado == 404:
        return False
    _exigir(estado == 200, "No se pudo leer el certificado PBFT")
    try:
        _campos(cert, "Certificado para otra altura", index=altura, seq=altura)
        vista = cert.get("view")
        _exigir(type(vista) is int and vista >= 0, "Vista de certificado inválida")
        _exigir(verificar_certificado(cert, bloque, replicas)[0], "Certificado PBFT inválido")
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BenchmarkError("Certificado PBFT inválido") from None
    return True


async def _fase(http, manifiesto, primario, votos, intervalo, drenaje, analitica, stop_event):
    replicas = manifiesto["replicas"]
    iniciadas = {}
    conteos = Counter()
    consultas = Counter()
    observadas = {}
    certificadas = {}
    fin_envios = asyncio.Event()
    corte = asyncio.Event()
    motivo = None
    loop = asyncio.get_running_loop()
    inicio = perf_counter()
    fin = inicio + (len(votos) - 1) * intervalo + drenaje
    plazo = asyncio.timeout_at(loop.time() + max(0, fin - perf_counter()))

    def cortar(causa, *, inmediato=False):
        nonlocal fin, motivo
        if motivo is None:
            motivo = causa
            corte.set()
        elif not inmediato:
            return
        nuevo_fin = min(fin, perf_counter() + (0 if inmediato else drenaje))
        if nuevo_fin < fin and not plazo.expired():
            fin = nuevo_fin
            plazo.reschedule(loop.time() + max(0, fin - perf_counter()))

    def corte_activo():
        if stop_event is not None and stop_event.is_set():
            cortar(MOTIVO_CORTE)
        return corte.is_set()

    async def esperar_corte():
        await stop_event.wait()
        corte_activo()

    def comprobar_plazo():
        corte_activo()
        _exigir(perf_counter() < fin, "Se agotó el plazo de observación")

    http.antes_de_leer = comprobar_plazo

    async def consultar_analitica(limite):
        if corte_activo() or perf_counter() >= min(limite, fin):
            return
        estado, _ = await http.pedir(primario, "/ai/analytics", estados=(200, 503), sin_cuerpo=True)
        _exigir(estado in (200, 503), "Consulta de analítica fallida")
        consultas[str(estado)] += 1

    async def enviar(grupo):
        analisis = []
        try:
            for turno, tx in enumerate(votos):
                previsto = inicio + turno * intervalo
                restante = previsto - perf_counter()
                if restante > 0:
                    try:
                        async with asyncio.timeout(restante):
                            await corte.wait()
                    except TimeoutError:
                        pass
                else:
                    await asyncio.sleep(0)
                if corte_activo():
                    break
                limite = min(previsto + intervalo, fin)
                if perf_counter() >= limite:
                    continue
                tx_id = tx["tx_id"]
                iniciadas[tx_id] = (perf_counter(), tx)
                if analitica and all(tarea.done() for tarea in analisis):
                    analisis = [grupo.create_task(vigilar(consultar_analitica, limite))
                                for _ in range(2)]
                try:
                    estado, admision = await http.pedir(primario, "/transactions", tx=tx)
                except (BenchmarkError, asyncio.CancelledError):
                    conteos["ambiguas"] += 1
                    raise
                if estado is None:
                    conteos["ambiguas"] += 1
                    raise BenchmarkError("No se pudo determinar si el POST fue admitido")
                if estado != 200:
                    conteos["rechazadas"] += 1
                    raise BenchmarkError(f"Admisión HTTP {estado}")
                if admision.get("status") != "pending" or admision.get("tx_id") != tx_id:
                    conteos["ambiguas"] += 1
                    raise BenchmarkError("Respuesta de admisión inesperada")
                conteos["admitidas"] += 1
        finally:
            fin_envios.set()

    async def leer_altura(replica):
        try:
            return _salud(await http.get(replica, "/health"), manifiesto, replica)
        except BenchmarkError as error:
            cortar(str(error), inmediato=True)
            raise

    async def observar():
        alturas = [0] * REPLICAS
        bloques = {}
        arboles = {}
        ubicaciones = {}
        llegadas_pruebas = {}
        rondas_pruebas = Counter()
        certificados = set()
        sin_certificado = set()
        proxima_red = inicio + 2
        while perf_counter() < fin:
            if fin_envios.is_set() and len(certificadas) == len(iniciadas):
                break
            turno = perf_counter()
            nuevas = await _consultar_replicas(leer_altura, replicas)
            _exigir(all(vieja <= nueva <= len(iniciadas) for vieja, nueva in zip(alturas, nuevas)),
                    "Retroceso de altura o actividad ajena al ensayo")
            alturas = nuevas
            if turno >= proxima_red:
                for replica in replicas:
                    _red(await http.get(replica, "/network"), replicas, replica)
                proxima_red = turno + 2
            for altura in range(len(bloques) + 1, min(alturas) + 1):
                pagina = await http.get(primario, f"/blocks?order=asc&page={altura}&size=1")
                lote = pagina.get("blocks")
                _exigir(isinstance(lote, list) and len(lote) == 1 and isinstance(lote[0], dict),
                        "Bloque confirmado ausente")
                bloque = lote[0]
                cabecera = bloque.get("header")
                _exigir(isinstance(cabecera, dict), "Encabezado de bloque inválido")
                anterior = manifiesto["genesis_hash"] if altura == 1 else bloques[altura - 1]["hash"]
                _campos(cabecera, "Encabezado PBFT inesperado", index=altura, difficulty=0,
                        nonce=0, previous_hash=anterior)
                hash_bloque = bloque.get("hash")
                _exigir(isinstance(hash_bloque, str) and re.fullmatch(r"[a-f0-9]{64}", hash_bloque),
                        "Hash de bloque inválido")
                txs = bloque.get("transactions")
                _exigir(isinstance(txs, list) and 1 <= len(txs) <= len(votos), "Bloque inesperado")
                for posicion, tx in enumerate(txs):
                    _exigir(isinstance(tx, dict) and isinstance(tx.get("tx_id"), str),
                            "Transacción de bloque inválida")
                    tx_id = tx["tx_id"]
                    _exigir(tx_id in iniciadas and tx == iniciadas[tx_id][1] and tx_id not in ubicaciones,
                            "Transacción no coincide con el voto firmado del ensayo")
                    ubicaciones[tx_id] = (altura, posicion)
                bloques[altura] = bloque
                arboles[altura] = MerkleTree.from_leaves(leaf_hash(tx) for tx in txs)

            solicitados = set()
            for tx_id, (altura, posicion) in ubicaciones.items():
                if tx_id in certificadas:
                    continue
                bloque = bloques[altura]
                if tx_id not in observadas:
                    if rondas_pruebas[tx_id] >= MAX_RONDAS_PRUEBAS:
                        continue
                    rondas_pruebas[tx_id] += 1
                    llegadas = llegadas_pruebas.setdefault(tx_id, {})
                    llegada = await _confirmar(http, replicas, tx_id, bloque,
                                               arboles[altura], posicion, llegadas)
                    comprobar_plazo()
                    if llegada is None:
                        continue
                    observadas[tx_id] = (llegada - iniciadas[tx_id][0]) * 1000
                if altura not in certificados and altura not in solicitados:
                    solicitados.add(altura)
                    valido = await _certificado(http, primario, bloque, replicas)
                    comprobar_plazo()
                    if valido:
                        certificados.add(altura)
                    else:
                        _exigir(altura not in sin_certificado, "Bloque sin certificado PBFT verificable")
                        sin_certificado.add(altura)
                if altura in certificados:
                    certificadas[tx_id] = observadas[tx_id]
            if fin_envios.is_set() and len(certificadas) == len(iniciadas):
                break
            await asyncio.sleep(max(0, min(turno + SONDEO, fin) - perf_counter()))

    async def vigilar(funcion, *args, inmediato=False):
        try:
            await funcion(*args)
        except BenchmarkError as error:
            cortar(str(error), inmediato=inmediato)

    try:
        async with plazo:
            async with asyncio.TaskGroup() as vigilancia:
                aviso = vigilancia.create_task(esperar_corte()) if stop_event is not None else None
                try:
                    async with asyncio.TaskGroup() as grupo:
                        grupo.create_task(vigilar(enviar, grupo))
                        grupo.create_task(vigilar(observar, inmediato=True))
                    corte_activo()
                finally:
                    if aviso is not None:
                        aviso.cancel()
    except TimeoutError:
        motivo = motivo or "Se agotó el plazo de observación"
    completo = motivo is None and len(certificadas) == len(votos)
    if not completo and motivo is None:
        motivo = "Quedaron turnos omitidos o votos sin confirmación certificada"
    return {
        "completo": completo, "motivo": motivo,
        "duracion_s": round(perf_counter() - inicio, 3),
        "programadas": len(votos), "omitidas": len(votos) - len(iniciadas),
        "intentadas": len(iniciadas), "admitidas": conteos["admitidas"],
        "ambiguas": conteos["ambiguas"], "rechazadas": conteos["rechazadas"],
        "observadas": len(observadas), "certificadas": len(certificadas),
        "latencia_ms": _latencias(certificadas.values()),
        "latencia_observada_ms": _latencias(observadas.values()),
        "lecturas_analitica": dict(consultas), "lecturas_http": http.lecturas,
    }


async def measure(baseline, analytics, *, votes=2, interval=1.0, drain=5.0, transport=None,
                  between_phases=None, stop_event: asyncio.Event | None = None):
    """Ejecuta dos fases aisladas y devuelve métricas agregadas.

    Con between_phases, la corrutina de recambio se espera tras completar la
    primera fase y antes de comprobar la segunda. Puede rechazar el recambio
    con BenchmarkError para conservar el resultado parcial.
    stop_event permite detener nuevos votos y consultas de carga. Se conservan
    las métricas parciales y se observan los votos ya enviados dentro del drenaje.
    """
    _exigir(type(votes) is int and 1 <= votes <= MAX_VOTOS, "Cantidad de votos fuera de rango")
    _exigir(type(interval) in (int, float) and 0.5 <= interval <= 2,
            "Intervalo entre votos fuera de rango")
    _exigir(type(drain) in (int, float) and 1 <= drain <= 10, "Drenaje fuera de rango")
    base, extremos_a, ids_a, llaves_a = _normalizar(baseline)
    carga, extremos_b, ids_b, llaves_b = _normalizar(analytics)
    _exigir(not (extremos_a & extremos_b or ids_a & ids_b or llaves_a & llaves_b)
            and base["transfer_network_id"] != carga["transfer_network_id"],
            "Las fases requieren despliegues desechables distintos")
    for campo in ("genesis_hash", "transfer_activation_height", "p2p_tls"):
        _exigir(base[campo] == carga[campo], "Las fases requieren parámetros equivalentes")
    max_lecturas = max(LECTURAS_BASE, LECTURAS_POR_VOTO * votes)
    resultado = {"parametros": {"votos_por_fase": votes, "intervalo_s": interval,
                                "drenaje_s": drain, "sondeo_s": SONDEO,
                                "max_lecturas_por_fase": max_lecturas}}

    def comprobar_corte():
        if stop_event is not None and stop_event.is_set():
            raise _CorteSolicitado(MOTIVO_CORTE)

    async with AsyncExitStack() as sesiones:
        async def abrir_cliente():
            return await sesiones.enter_async_context(httpx.AsyncClient(
                trust_env=False, follow_redirects=False, transport=transport,
                headers={"Accept-Encoding": "identity"}, limits=httpx.Limits(max_connections=8)
            ))

        try:
            comprobar_corte()
            cliente = await abrir_cliente()
            if between_phases is None:
                try:
                    async with asyncio.timeout(2 * LIMITE_PREFLIGHT):
                        for manifiesto in (base, carga):
                            await _preflight(_HTTP(cliente, comprobar_corte), manifiesto)
                except TimeoutError:
                    raise BenchmarkError("Se agotó el plazo de comprobación inicial") from None
            for fase, manifiesto in (("sin_analitica", base), ("con_analitica", carga)):
                comprobar_corte()
                if fase == "con_analitica" and between_phases is not None:
                    await sesiones.aclose()
                    comprobar_corte()
                    await between_phases()
                    comprobar_corte()
                    cliente = await abrir_cliente()
                http = _HTTP(cliente, comprobar_corte, max_lecturas=max_lecturas)
                try:
                    async with asyncio.timeout(LIMITE_PREFLIGHT):
                        # La vista puede cambiar mientras se ejecuta la otra fase.
                        primario = await _preflight(http, manifiesto)
                except TimeoutError:
                    raise BenchmarkError("Se agotó el plazo de comprobación previa a la carga") from None
                comprobar_corte()
                medicion = await _fase(http, manifiesto, primario, _votos(votes), interval, drain,
                                       analitica=fase == "con_analitica", stop_event=stop_event)
                resultado[fase] = medicion
                if not medicion["completo"]:
                    break
        except _CorteSolicitado as error:
            resultado["motivo"] = str(error)
        except BenchmarkError as error:
            if "sin_analitica" not in resultado:
                raise
            resultado["motivo"] = str(error)
    resultado["completo"] = resultado.get("con_analitica", {}).get("completo", False)
    return resultado


def _leer_manifiesto(ruta):
    with ruta.open(encoding="utf-8") as archivo:
        contenido = archivo.read(MAX_MANIFIESTO + 1)
    _exigir(len(contenido) <= MAX_MANIFIESTO, "Manifiesto demasiado grande")
    return json.loads(contenido)


async def _confirmar_recambio():
    print("Detenga la red sin analítica e inicie la red con analítica. "
          "Escriba continuar para comprobar la segunda red.", file=sys.stderr, flush=True)
    try:
        respuesta = input()
    except EOFError:
        respuesta = ""
    _exigir(respuesta.strip().lower() == "continuar", "No se confirmó el recambio de red")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("baseline", type=Path)
    parser.add_argument("analytics", type=Path)
    parser.add_argument("--votes", type=int, default=2)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--drain", type=float, default=5.0)
    parser.add_argument("--secuencial", action="store_true",
                        help="Espera el recambio manual de red entre fases")
    args = parser.parse_args()
    if args.secuencial and not sys.stdin.isatty():
        parser.error("--secuencial requiere una terminal interactiva")
    try:
        base, carga = map(_leer_manifiesto, (args.baseline, args.analytics))
        informe = asyncio.run(measure(
            base, carga, votes=args.votes, interval=args.interval, drain=args.drain,
            between_phases=_confirmar_recambio if args.secuencial else None,
        ))
    except BenchmarkError as error:
        parser.exit(1, f"{error}\n")
    except (OSError, ValueError):
        parser.exit(1, "No se pudieron leer los manifiestos\n")
    print(json.dumps(informe, ensure_ascii=False))
    return 0 if informe["completo"] else 1


if __name__ == "__main__":
    sys.exit(main())
