"""Administra una lista W3C Bitstring Status List firmada por el emisor."""
import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import gzip
from pathlib import Path
import secrets
import sqlite3
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from blockchain.contracts.vc_export import CONTEXTO_VC
from scripts.verificar_vc import fetch_http

TAMANO = 16 * 1024
CAPACIDAD = TAMANO * 8
TIPO_JWS = "vc+jwt"


def validar_url(url):
    partes = urlsplit(url)
    origen = (partes.hostname, partes.port or 443)
    if (partes.scheme != "https" or not partes.hostname or partes.username is not None
            or partes.password is not None or partes.fragment or partes.query
            or any(c.isspace() for c in url)):
        raise ValueError("Se requiere una URL HTTPS sin credenciales, consulta ni fragmento")
    return origen


def _identidad(emisor, perfil, lista, kid, llave):
    if not isinstance(llave, rsa.RSAPrivateKey) or llave.key_size < 2048:
        raise ValueError("Se requiere una llave RSA de al menos 2048 bits")
    if validar_url(perfil) != validar_url(lista) or validar_url(perfil) != validar_url(kid):
        raise ValueError("El perfil, la lista y la JWK deben tener el mismo origen")
    if len({perfil, lista, kid}) != 3:
        raise ValueError("El perfil, la lista y la JWK requieren URL distintas")
    publica = llave.public_key().public_bytes(serialization.Encoding.DER,
                                              serialization.PublicFormat.SubjectPublicKeyInfo)
    return emisor, perfil, lista, kid, publica


def iniciar(registro, emisor, perfil, lista, kid, llave):
    """Vincula un registro nuevo a una lista, emisor y llave concretos."""
    identidad = _identidad(emisor, perfil, lista, kid, llave)
    with registro.open("xb"):
        pass
    with _conexion(registro) as db:
        db.execute("CREATE TABLE identidad (emisor TEXT, perfil TEXT, lista TEXT, kid TEXT, publica BLOB)")
        db.execute("INSERT INTO identidad VALUES (?, ?, ?, ?, ?)", identidad)
        db.execute("""CREATE TABLE entradas (credencial TEXT PRIMARY KEY, tx TEXT NOT NULL,
                   indice INTEGER UNIQUE NOT NULL, revocada INTEGER NOT NULL DEFAULT 0)""")


@contextmanager
def _conexion(registro):
    db = sqlite3.connect(registro.resolve().as_uri() + "?mode=rw", uri=True)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def _vincular(db, emisor, perfil, kid, llave):
    identidad = db.execute("SELECT * FROM identidad").fetchone()
    lista = identidad[2]
    if identidad != _identidad(emisor, perfil, lista, kid, llave):
        raise ValueError("El registro pertenece a otra identidad de emisión")
    return lista


def asignar(registro, emisor, perfil, kid, llave, credencial, tx):
    """Reserva un índice aleatorio persistente para la misma emisión."""
    with _conexion(registro) as db:
        lista = _vincular(db, emisor, perfil, kid, llave)
        entrada = db.execute("SELECT tx, indice, revocada FROM entradas WHERE credencial = ?",
                             (credencial,)).fetchone()
        if entrada:
            guardada, indice, revocada = entrada
            if guardada != tx or revocada:
                raise ValueError("La entrada de estado existente ya no permite emitir")
        else:
            ocupados = {i for (i,) in db.execute("SELECT indice FROM entradas")}
            disponibles = [i for i in range(CAPACIDAD) if i not in ocupados]
            if not disponibles:
                raise ValueError("La lista no tiene índices disponibles")
            indice = secrets.choice(disponibles)
            db.execute("INSERT INTO entradas (credencial, tx, indice) VALUES (?, ?, ?)",
                       (credencial, tx, indice))
    return {"id": f"{lista}#{indice}", "type": "BitstringStatusListEntry",
            "statusPurpose": "revocation", "statusListIndex": str(indice),
            "statusListCredential": lista}


def actualizar(registro, salida, emisor, perfil, kid, llave, consultar):
    """Consulta el nodo y genera un JWS publicable con las revocaciones confirmadas."""
    if registro.resolve() == salida.resolve() or (salida.exists() and salida.samefile(registro)):
        raise ValueError("La salida debe ser distinta del registro de estado")
    with _conexion(registro) as db:
        _vincular(db, emisor, perfil, kid, llave)
        pendientes = db.execute("SELECT credencial, tx FROM entradas WHERE revocada = 0").fetchall()
        estados = {}
        if pendientes:
            resumen = consultar(f"/credentials/issuer/{emisor}")
            if resumen["issuer_address"] != emisor:
                raise ValueError("El nodo devolvió el resumen de otro emisor")
            estados = {item["credential_id"]: item for item in resumen["credentials"]}
        for cid, tx in pendientes:
            estado = estados.get(cid, {})
            if (estado.get("tx_id") != tx or estado.get("issuer_address") != emisor
                    or estado.get("status") not in {"CONFIRMED", "EXPIRED", "REVOKED"}):
                raise ValueError("El nodo no confirma una emisión registrada")
            if estado["status"] == "REVOKED":
                db.execute("UPDATE entradas SET revocada = 1 WHERE credencial = ?", (cid,))

    with _conexion(registro) as db:
        lista = _vincular(db, emisor, perfil, kid, llave)
        bits = bytearray(TAMANO)
        for (indice,) in db.execute("SELECT indice FROM entradas WHERE revocada = 1"):
            bits[indice // 8] |= 0x80 >> (indice % 8)
        encoded = base64.urlsafe_b64encode(gzip.compress(bits, mtime=0)).rstrip(b"=").decode("ascii")
        ahora = datetime.now(timezone.utc).replace(microsecond=0)
        vencimiento = ahora + timedelta(days=1)
        claims = {
            "@context": [CONTEXTO_VC],
            "id": lista, "type": ["VerifiableCredential", "BitstringStatusListCredential"],
            "issuer": perfil, "iss": perfil,
            "validFrom": ahora.isoformat().replace("+00:00", "Z"),
            "validUntil": vencimiento.isoformat().replace("+00:00", "Z"),
            "nbf": int(ahora.timestamp()), "exp": int(vencimiento.timestamp()),
            "credentialSubject": {"id": lista + "#list", "type": "BitstringStatusList",
                                  "statusPurpose": "revocation", "encodedList": "u" + encoded},
        }
        token = jwt.encode(claims, llave, algorithm="RS256", headers={"kid": kid, "typ": TIPO_JWS})
        archivo = NamedTemporaryFile(dir=salida.parent, mode="w", encoding="utf-8", delete=False)
        temporal = Path(archivo.name)
        try:
            with archivo:
                archivo.write(token)
            temporal.replace(salida)
        finally:
            temporal.unlink(missing_ok=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("registro", type=Path, help="Base SQLite privada de índices de revocación")
    ap.add_argument("--emisor", required=True)
    ap.add_argument("--perfil", required=True)
    ap.add_argument("--kid", required=True)
    ap.add_argument("--llave", type=Path, required=True)
    sub = ap.add_subparsers(dest="accion", required=True)
    alta = sub.add_parser("iniciar", help="Crea un registro nuevo")
    alta.add_argument("lista", help="URL HTTPS permanente de la lista")
    publicacion = sub.add_parser("actualizar", help="Genera la lista para publicar por HTTPS")
    publicacion.add_argument("salida", type=Path)
    publicacion.add_argument("--nodo", required=True)
    args = ap.parse_args(argv)
    try:
        llave = serialization.load_pem_private_key(args.llave.read_bytes(), password=None)
        if args.accion == "iniciar":
            iniciar(args.registro, args.emisor, args.perfil, args.lista, args.kid, llave)
        else:
            if args.salida.exists() and args.salida.samefile(args.llave):
                raise ValueError("La salida debe ser distinta de la llave privada")
            actualizar(args.registro, args.salida, args.emisor, args.perfil, args.kid, llave,
                       fetch_http(args.nodo))
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        ap.exit(1, f"No se pudo preparar la lista: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
