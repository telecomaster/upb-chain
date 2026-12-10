"""Verificación OTS sin red contra cabeceras Bitcoin fijadas por el operador."""

import hashlib
import json
import re
from pathlib import Path

from blockchain.anchoring import (
    MAGIC, MAX_PRUEBA_OTS, OP_SHA256, TAG_BITCOIN, TAG_PENDING, VERSION,
    altura_bitcoin, atestaciones, digest_de_bloque, uri_pendiente,
)

MAX_REFERENCIA = 1_000_000


def cargar_referencia(ruta: Path) -> dict[int, tuple[str, bytes]]:
    """Lee las alturas, hashes y cabeceras copiadas de un nodo Bitcoin de confianza."""
    with ruta.open(encoding="utf-8") as archivo:
        contenido = archivo.read(MAX_REFERENCIA + 1)
    if len(contenido) > MAX_REFERENCIA:
        raise ValueError("referencia Bitcoin demasiado grande")
    filas = json.loads(contenido)
    if not isinstance(filas, list):
        raise ValueError("la referencia Bitcoin debe ser una lista")
    referencias = {}
    for fila in filas:
        if not isinstance(fila, dict) or set(fila) != {"height", "hash", "header"}:
            raise ValueError("entrada de referencia Bitcoin inválida")
        altura, hash_fijado, cabecera_hex = fila["height"], fila["hash"], fila["header"]
        if (type(altura) is not int or not 0 <= altura <= 0xFFFFFFFF or altura in referencias
                or not isinstance(hash_fijado, str) or not re.fullmatch(r"[a-f0-9]{64}", hash_fijado)
                or not isinstance(cabecera_hex, str) or not re.fullmatch(r"[a-f0-9]{160}", cabecera_hex)):
            raise ValueError("altura, hash o cabecera Bitcoin inválidos")
        cabecera = bytes.fromhex(cabecera_hex)
        hash_calculado = hashlib.sha256(hashlib.sha256(cabecera).digest()).digest()[::-1].hex()
        if hash_calculado != hash_fijado:
            raise ValueError(f"cabecera Bitcoin distinta del hash fijado en altura {altura}")
        referencias[altura] = (hash_fijado, cabecera[36:68])
    return referencias


def verificar_ots(prueba: bytes, block_hash: str, referencias: dict | None = None) -> dict:
    """Vincula el digest esperado a la raíz Merkle de una cabecera de confianza."""
    referencias = referencias or {}
    cabecera_ots = MAGIC + bytes([VERSION, OP_SHA256])
    try:
        digest = digest_de_bloque(block_hash)
        prefijo = cabecera_ots + digest
        if len(prueba) > MAX_PRUEBA_OTS or not prueba.startswith(prefijo):
            raise ValueError("formato o digest OTS distinto del esperado")
        pendientes = False
        hay_bitcoin = False
        otras = False
        verificadas = {}
        for _, _, mensaje, tipo, carga in atestaciones(prueba[len(prefijo):], digest):
            if tipo == TAG_BITCOIN:
                hay_bitcoin = True
                altura = altura_bitcoin(carga)
                if altura in referencias:
                    hash_fijado, raiz = referencias[altura]
                    if mensaje == raiz:
                        verificadas[altura] = hash_fijado
            elif tipo == TAG_PENDING:
                uri_pendiente(carga)
                pendientes = True
            else:
                otras = True
    except ValueError:
        return {"status": "unverifiable", "reason": "invalid_proof"}
    if verificadas:
        altura = min(verificadas)
        return {"status": "verified", "height": altura, "hash": verificadas[altura]}
    if pendientes and not hay_bitcoin and not otras:
        return {"status": "pending"}
    return {"status": "unverifiable", "reason": "no_matching_reference"}
