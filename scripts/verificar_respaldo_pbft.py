"""Verifica una copia PBFT operativa sin abrir puertos ni escribir en el origen."""

import argparse
import hashlib
import json
import logging
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from blockchain.consensus.pbft import ReplicaSet
from blockchain.contracts.base import tx_type_of
from blockchain.core.chain import Blockchain
from blockchain.core.merkle import MerkleTree, leaf_hash, verify_proof
from blockchain.core.transaction import TransactionType


BASE = "chain.db"
MANIFIESTO = "replicas.json"
AJUSTES = "restauracion.json"
CONTROL = "checkpoint.json"
METADATOS = {MANIFIESTO, AJUSTES, CONTROL}
MIB = 1024 * 1024
MAX_METADATOS_BYTES = MIB
MAX_BASE_MIB = 256


class ErrorVerificacion(ValueError):
    """Error que se puede mostrar sin revelar contenido del respaldo."""


def exigir(condicion, mensaje):
    if not condicion:
        raise ErrorVerificacion(mensaje)


def copiar_limitado(lectura, escritura, limite):
    """Copia como máximo el límite, aun si el archivo crece tras la inspección."""
    restante = limite
    while bloque := lectura.read(min(MIB, restante + 1)):
        exigir(len(bloque) <= restante, "El contenido excede el límite de tamaño")
        escritura.write(bloque)
        restante -= len(bloque)


def copiar_entradas(origen, destino, limites):
    """Copia archivos exactos, sin extraer rutas ni copiar diarios de SQLite."""
    if origen.is_dir():
        entradas = []
        for ruta in origen.iterdir():
            exigir(ruta.name in limites, "Archivos inesperados en el directorio")
            exigir(not ruta.is_symlink() and ruta.is_file(), "Se esperaba un archivo regular")
            exigir(ruta.stat().st_size <= limites[ruta.name], "El archivo excede el límite de tamaño")
            entradas.append(ruta)
        exigir(len(entradas) == len(limites), "Faltan archivos en el directorio")
        for ruta in entradas:
            with ruta.open("rb") as lectura, (destino / ruta.name).open("xb") as escritura:
                copiar_limitado(lectura, escritura, limites[ruta.name])
        return

    exigir(origen.is_file(), "Se esperaba un archivo ZIP regular")
    exigir(origen.stat().st_size <= sum(limites.values()) + MIB, "El ZIP excede el límite de tamaño")
    with ZipFile(origen) as zip_:
        entradas = zip_.infolist()
        exigir(len(entradas) == len(limites) and {e.filename for e in entradas} == limites.keys(),
               "Entradas ZIP inesperadas, faltantes o duplicadas")
        exigir(all(e.file_size <= limites[e.filename] for e in entradas),
               "Una entrada ZIP excede el límite de tamaño")
        for entrada in entradas:
            with zip_.open(entrada) as lectura, (destino / entrada.filename).open("xb") as escritura:
                copiar_limitado(lectura, escritura, limites[entrada.filename])


def sha256(archivo):
    with archivo.open("rb") as lectura:
        return hashlib.file_digest(lectura, "sha256").hexdigest()


def objeto_json(ruta):
    datos = json.loads(ruta.read_text(encoding="utf-8-sig"))
    exigir(isinstance(datos, dict), "Se esperaba un objeto JSON en los metadatos")
    return datos


def verificar_metadatos(args, copia):
    esperado = {
        "chain_id": args.chain_id,
        "consensus": "pbft",
        "transfer_activation_height": args.activacion_transferencias,
        "mining_difficulty": args.dificultad,
        "snapshot_interval": args.intervalo_fotos,
        "revalidate_on_start": "full",
    }
    ajustes = objeto_json(copia / AJUSTES)
    control = objeto_json(copia / CONTROL)
    exigir(all(type(ajustes.get(k)) is type(v) and ajustes.get(k) == v
               for k, v in esperado.items()), "Ajustes operativos inesperados")
    exigir(type(control.get("format_version")) is int and control["format_version"] == 1,
           "Versión del punto de control incompatible")
    nodo = ajustes.get("node_id")
    exigir(isinstance(nodo, str) and nodo == control.get("node_id"), "Réplicas inconsistentes")
    exigir(type(control.get("height")) is int and control["height"] == args.altura
           and control.get("genesis_hash") == args.genesis and control.get("tip_hash") == args.punta,
           "Metadatos del punto de control inesperados")

    digesto_manifiesto = sha256(copia / MANIFIESTO)
    exigir(digesto_manifiesto == args.sha256_manifiesto == control.get("replicas_sha256"),
           "SHA-256 del manifiesto distinto del esperado")
    exigir(sha256(copia / BASE) == control.get("chain_db_sha256"), "SHA-256 de SQLite distinto")
    if args.respaldo_base:
        exigir(sha256(args.respaldo_base) == control.get("backup_zip_sha256"),
               "SHA-256 del ZIP de la base distinto")
    if args.base_cifrada:
        exigir(args.base_cifrada.name == control.get("backup_file")
               and sha256(args.base_cifrada) == control.get("backup_encrypted_sha256"),
               "El archivo cifrado de la base difiere del registrado")
    replicas = ReplicaSet.from_file(copia / MANIFIESTO)
    exigir(replicas.get(nodo) is not None, "La réplica no pertenece al manifiesto")
    return nodo, replicas


def transaccion_con_prueba(cadena, tx_id, tipo):
    ubicacion = cadena.locate_transaction(tx_id)
    exigir(ubicacion is not None, f"Falta la transacción confirmada de tipo {tipo.value}")
    bloque, posicion = ubicacion
    transaccion = bloque.transactions[posicion]
    arbol = MerkleTree.from_leaves(leaf_hash(tx) for tx in bloque.transactions)
    exigir(tx_type_of(transaccion) == tipo.value
           and verify_proof(arbol.leaves[posicion], arbol.proof(posicion), bloque.header.merkle_root),
           f"Tipo o prueba Merkle incorrectos para {tipo.value}")
    return transaccion


def verificar_credencial(args, cadena):
    credenciales = cadena.contract_state("credentials")
    estado = credenciales.credential_status(args.credencial, cadena.height)["status"]
    exigir(estado == args.estado, f"Estado de credencial inesperado (esperado {args.estado}, observado {estado})")
    valida, _, _ = credenciales.verify_credential(args.credencial)
    exigir(valida == (estado == "CONFIRMED"), "Validez de credencial inconsistente con el estado público")
    credencial = credenciales.get(args.credencial)
    alta = transaccion_con_prueba(cadena, args.tx_alta, TransactionType.ISSUER_REGISTER)
    emision = transaccion_con_prueba(cadena, args.tx_emision, TransactionType.CREDENTIAL_ISSUE)
    exigir(emision["tx_id"] == credencial.tx_hash
           and alta["payload"]["issuer_address"] == credencial.issuer_address
           and credenciales.is_registered_issuer(credencial.issuer_address),
           "La emisión o el alta no corresponden a la credencial")
    if args.tx_revocacion:
        revocacion = transaccion_con_prueba(cadena, args.tx_revocacion, TransactionType.CREDENTIAL_REVOKE)
        exigir(revocacion["tx_id"] == credencial.revocation_tx, "La revocación no corresponde a la credencial")
    return estado


def verificar(args, copia):
    metadatos = dict.fromkeys(METADATOS, MAX_METADATOS_BYTES)
    base = {BASE: args.max_base_mib * MIB}
    if args.respaldo_base:
        copiar_entradas(args.paquete, copia, metadatos)
        copiar_entradas(args.respaldo_base, copia, base)
    else:
        copiar_entradas(args.paquete, copia, metadatos | base)
    nodo, replicas = verificar_metadatos(args, copia)
    with closing(sqlite3.connect((copia / BASE).as_uri() + "?mode=ro", uri=True)) as conexion:
        exigir(conexion.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
               "La comprobación de integridad de SQLite falló")
    with closing(Blockchain(
        node_id=nodo, data_dir=str(copia), consensus="pbft", replica_set=replicas,
        authority_address=args.autoridad, chain_id=args.chain_id, revalidate_on_start="full",
        initial_difficulty=args.dificultad, snapshot_interval=args.intervalo_fotos,
        transfer_activation_height=args.activacion_transferencias,
    )) as cadena:
        exigir(cadena.height == cadena.replayed_on_start == args.altura
               and cadena.chain[0].hash == args.genesis and cadena.last_block.hash == args.punta,
               "La cadena reproducida difiere del punto de control esperado")
        for bloque in cadena.chain[1:]:
            certificado = cadena.certificates.get(bloque.header.index)
            valido, _ = cadena.check_certificate(bloque, certificado)
            exigir(valido, f"Certificado PBFT inválido en altura {bloque.header.index}")
        estado = verificar_credencial(args, cadena)
        return {
            "altura": cadena.height, "genesis": args.genesis, "punta": args.punta,
            "certificados_verificados": cadena.height,
            "pruebas_merkle_verificadas": 3 if args.tx_revocacion else 2,
            "estado_esperado": args.estado, "estado_observado": estado,
        }


def sha256_argumento(valor):
    if not re.fullmatch(r"[0-9a-fA-F]{64}", valor):
        raise argparse.ArgumentTypeError("Se esperaba un SHA-256 hexadecimal")
    return valor.lower()


def argumentos(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paquete", type=Path, help="ZIP descifrado o directorio privado")
    parser.add_argument("--respaldo-base", type=Path, help="ZIP descifrado de SQLite si viene separado")
    parser.add_argument("--base-cifrada", type=Path, help="Paquete DPAPI original para cotejar su SHA-256")
    parser.add_argument("--max-base-mib", type=int, default=MAX_BASE_MIB,
                        help=f"Límite del tamaño de SQLite en MiB (predeterminado: {MAX_BASE_MIB})")
    for nombre in ("sha256-manifiesto", "genesis", "punta", "tx-alta", "tx-emision"):
        parser.add_argument(f"--{nombre}", type=sha256_argumento, required=True)
    for nombre in ("altura", "activacion-transferencias", "dificultad", "intervalo-fotos"):
        parser.add_argument(f"--{nombre}", type=int, required=True)
    parser.add_argument("--chain-id", required=True)
    parser.add_argument("--credencial", required=True)
    parser.add_argument("--estado", required=True, choices=("CONFIRMED", "REVOKED", "EXPIRED"))
    parser.add_argument("--tx-revocacion", type=sha256_argumento)
    parser.add_argument("--autoridad", help="Dirección pública de la autoridad de un génesis alternativo")
    args = parser.parse_args(argv)
    if args.max_base_mib < 1:
        parser.error("--max-base-mib debe ser un entero positivo")
    if args.estado == "REVOKED" and not args.tx_revocacion:
        parser.error("REVOKED requiere --tx-revocacion")
    return args


def main(argv=None):
    args = argumentos(argv)
    nivel_logs = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with TemporaryDirectory(prefix="upb-verificar-respaldo-") as temporal:
            resultado = verificar(args, Path(temporal))
    except ErrorVerificacion as error:
        print(f"Verificación fallida. {error}", file=sys.stderr)
        return 1
    except Exception:
        # Los errores de SQLite, JSON y reproducción pueden contener rutas o datos internos.
        print("Verificación fallida. No se pudo leer el paquete o reproducir la cadena PBFT.", file=sys.stderr)
        return 1
    finally:
        logging.disable(nivel_logs)
    print(json.dumps(resultado, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
