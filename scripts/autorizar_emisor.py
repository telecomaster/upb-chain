"""Comprueba la llave de génesis y firma el alta de un emisor sin conexión."""

import argparse
import json
import re
import sys
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_der_public_key

from blockchain.contracts.credential import CredentialContract
from blockchain.core.block import GENESIS_AUTHORITY_ADDRESS
from blockchain.core.transaction import create_issuer_register_transaction
from blockchain.core.wallet import Wallet, derive_address, public_key_from_private


class Argumentos(argparse.ArgumentParser):
    """Informa errores de sintaxis sin reproducir argumentos ingresados."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "Argumentos inválidos. Consulte --help.\n")


def main(argv=None) -> int:
    parser = Argumentos(description=__doc__)
    subcomandos = parser.add_subparsers(dest="accion", required=True)
    comprobar = subcomandos.add_parser("comprobar", help="Comprueba una billetera candidata.")
    comprobar.add_argument("billetera", type=Path)
    firmar = subcomandos.add_parser("firmar", help="Genera una transacción pública firmada.")
    firmar.add_argument("billetera", type=Path)
    firmar.add_argument("--emisor", required=True, help="Dirección pública UPB del emisor.")
    firmar.add_argument("--institucion", required=True, help="Código de institución autorizado.")
    firmar.add_argument("--nonce", type=int, required=True, help="Siguiente nonce de la autoridad.")
    firmar.add_argument("--salida", type=Path, required=True, help="Ruta nueva para la transacción JSON.")
    args = parser.parse_args(argv)

    esperada = GENESIS_AUTHORITY_ADDRESS
    try:
        billetera = Wallet.load(args.billetera)
        publica = public_key_from_private(billetera.private_key_hex)
        llave = load_der_public_key(bytes.fromhex(publica))
        direccion = derive_address(publica)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, UnsupportedAlgorithm):
        print(f"Billetera inválida o ilegible. Autoridad esperada {esperada}.", file=sys.stderr)
        return 1
    if (not isinstance(llave, ec.EllipticCurvePublicKey) or not isinstance(llave.curve, ec.SECP256K1)
            or billetera.address != direccion or billetera.public_key_hex != publica):
        print(f"Metadatos o llave de billetera inválidos. Autoridad esperada {esperada}.", file=sys.stderr)
        return 1
    if direccion != esperada:
        print(f"La billetera no corresponde a la autoridad esperada {esperada}.", file=sys.stderr)
        return 1
    if args.accion == "comprobar":
        print(f"Billetera válida para la autoridad {esperada}.")
        return 0

    if not re.fullmatch(r"UPB[0-9A-F]{32}", args.emisor):
        print("La dirección pública del emisor es inválida.", file=sys.stderr)
        return 1
    if args.institucion not in CredentialContract.AUTHORIZED_INSTITUTIONS:
        print("El código de institución no está autorizado.", file=sys.stderr)
        return 1
    if args.nonce < 1:
        print("El nonce debe ser un entero mayor que cero.", file=sys.stderr)
        return 1

    try:
        tx = create_issuer_register_transaction(
            direccion, args.emisor, args.institucion, billetera.private_key_hex, args.nonce)
        contenido = json.dumps(tx.to_dict(), ensure_ascii=False, indent=2) + "\n"
        with args.salida.open("x", encoding="utf-8") as archivo:
            archivo.write(contenido)
    except FileExistsError:
        print("El archivo de salida ya existe.", file=sys.stderr)
        return 1
    except (OSError, ValueError, UnsupportedAlgorithm):
        print("No se pudo guardar la transacción firmada.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
