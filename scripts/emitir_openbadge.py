"""Firma un diploma UPB confirmado como OpenBadgeCredential (VC 2.0, JWS RS256)."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from blockchain.contracts.vc_export import ACHIEVEMENT_TYPE, CONTEXTO_VC, CONTEXTO_OB3
from blockchain.contracts.openbadge_svg import publicar_svg
from scripts.estado_openbadge import asignar
from scripts.verificar_diploma import objeto_sin_duplicados, verificar_diploma
from scripts.verificar_vc import fetch_http


def emitir(diploma, emisor, perfil, base, llave, consultar, *, kid=None, registro=None):
    """Comprueba la emisión original y firma exclusivamente la proyección pública."""
    if not isinstance(llave, rsa.RSAPrivateKey) or llave.key_size < 2048:
        raise ValueError("Se requiere una llave RSA de al menos 2048 bits")
    if (base is None) == (registro is None) or (registro is not None and not kid):
        raise ValueError("Indique un registro con kid o una base pública para el estado anterior")
    for url in (perfil,) if base is None else (perfil, base):
        partes = urlsplit(url)
        if partes.scheme != "https" or not partes.hostname or partes.username or partes.password:
            raise ValueError("El perfil y la base pública deben ser direcciones HTTPS")
    if kid is not None:
        clave_url = urlsplit(kid)
        if (clave_url.scheme, clave_url.netloc) != ("https", urlsplit(perfil).netloc):
            raise ValueError("La URL de la llave debe pertenecer al sitio HTTPS del perfil emisor")
    verificado = verificar_diploma(diploma, emisor)
    cid = verificado["credencial"]
    ruta = f"/credentials/verify/{cid}"
    estado = consultar(ruta)
    if (estado.get("status") != "CONFIRMED" or estado.get("valid") is not True
            or estado.get("pending_revocation") or estado.get("tx_id") != diploma["tx_id"]):
        raise ValueError("La emisión debe estar confirmada, vigente y sin revocación pendiente")
    datos = diploma["payload"]
    sujeto = f"urn:upb-chain:address:{diploma['recipient']}"
    identificador = f"urn:upb-chain:openbadge:{diploma['tx_id']}"
    claims = {
        "@context": [CONTEXTO_VC, CONTEXTO_OB3],
        "id": identificador, "type": ["VerifiableCredential", "OpenBadgeCredential"],
        "name": datos["degree"],
        "issuer": {"id": perfil, "type": ["Profile"], "name": estado["credential"]["institution"]},
        "credentialSubject": {
            "id": sujeto, "type": ["AchievementSubject"],
            "achievement": {
                "id": f"urn:upb-chain:credential:{cid}", "type": ["Achievement"],
                "achievementType": ACHIEVEMENT_TYPE[datos["credential_type"]],
                "name": datos["degree"], "description": datos["program"],
                "criteria": {"narrative": "Título otorgado por el emisor registrado en UPB-Chain."},
            },
        },
        "iss": perfil, "sub": sujeto, "jti": identificador,
    }
    for campo, fecha_vc, fecha_jwt in (("issue_date", "validFrom", "nbf"),
                                       ("expiry_date", "validUntil", "exp")):
        if datos.get(campo):
            instante = datetime.fromisoformat(datos[campo])
            if instante.tzinfo is None:
                instante = instante.replace(tzinfo=timezone.utc)
            utc = instante.astimezone(timezone.utc)
            claims[fecha_vc] = utc.isoformat().replace("+00:00", "Z")
            claims[fecha_jwt] = utc.timestamp() if utc.microsecond else int(utc.timestamp())
    cabecera = {"kid": kid} if kid else {
        "jwk": jwt.algorithms.RSAAlgorithm.to_jwk(llave.public_key(), as_dict=True)}
    if registro is None:
        claims["credentialStatus"] = {"id": base.rstrip("/") + ruta, "type": "urn:upb-chain:status"}
    else:
        claims["credentialStatus"] = asignar(registro, emisor, perfil, kid, llave, cid, diploma["tx_id"])
    return jwt.encode(claims, llave, algorithm="RS256", headers=cabecera)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("diploma", type=Path, help="Archivo firmado descargado desde la billetera")
    ap.add_argument("salida", type=Path, help="Nuevo archivo JWT o directorio existente para publicar el SVG")
    ap.add_argument("--emisor", required=True, help="Dirección UPB autorizada de origen")
    ap.add_argument("--perfil", required=True, help="URL HTTPS del perfil institucional del emisor")
    ap.add_argument("--kid", help="URL HTTPS de la JWK pública en el sitio del perfil institucional")
    modo = ap.add_mutually_exclusive_group(required=True)
    modo.add_argument("--base-publica", help="URL HTTPS del nodo para el estado anterior")
    modo.add_argument("--registro-estado", type=Path, help="Registro privado de Bitstring Status List")
    ap.add_argument("--nodo", required=True, help="Nodo de confianza para consultar el estado")
    ap.add_argument("--llave", type=Path, required=True, help="Archivo PEM RSA local del emisor")
    args = ap.parse_args(argv)
    try:
        diploma = json.loads(args.diploma.read_text(encoding="utf-8"),
                             object_pairs_hook=objeto_sin_duplicados)
        llave = serialization.load_pem_private_key(args.llave.read_bytes(), password=None)
        token = emitir(diploma, args.emisor, args.perfil, args.base_publica, llave,
                       fetch_http(args.nodo), kid=args.kid, registro=args.registro_estado)
        if args.salida.is_dir():
            publicar_svg(args.salida, diploma, token)
        else:
            with args.salida.open("x", encoding="utf-8") as salida:
                salida.write(token)
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        ap.exit(1, f"No se pudo emitir el diploma: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
