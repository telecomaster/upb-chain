"""Prepara una cadena PoW aislada con credenciales ficticias."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from blockchain.consensus.proof_of_work import ProofOfWork
from blockchain.contracts.credential import generate_credential_id
from blockchain.core.chain import Blockchain
from blockchain.core.transaction import (
    create_credential_transaction,
    create_issuer_register_transaction,
    create_revoke_transaction,
)
from blockchain.core.wallet import Wallet


def origen_docente(valor):
    """Acepta el origen HTTP de la práctica en loopback IPv4."""
    try:
        url = urlsplit(valor)
        if (url.scheme != "http" or url.hostname not in {"localhost", "127.0.0.1"}
                or not url.port or url.username is not None
                or url.path not in ("", "/") or url.query or url.fragment
                or any(c.isspace() or c in "\\?#" for c in valor)):
            raise ValueError()
    except ValueError:
        raise argparse.ArgumentTypeError("Indique un origen HTTP en loopback con puerto.") from None
    return valor.rstrip("/")


def _confirmar(cadena, *transacciones):
    for tx in transacciones:
        ok, motivo = cadena.add_transaction(tx)
        if not ok:
            raise RuntimeError(motivo)
    candidato = cadena.create_candidate_block()
    resultado = ProofOfWork(difficulty=candidato.header.difficulty).mine(candidato, timeout=20)
    if resultado is None:
        raise RuntimeError("No se completó el minado de práctica.")
    ok, motivo = cadena.add_block(resultado.block)
    if not ok:
        raise RuntimeError(motivo)


def _muestras(cadena, autoridad):
    emisor = Wallet.generate()
    estudiantes = [Wallet.generate(), Wallet.generate()]
    _confirmar(cadena, create_issuer_register_transaction(
        autoridad.address, emisor.address, "UPB", autoridad.private_key_hex, nonce=1,
    ))
    emisiones = []
    for numero, estudiante in enumerate(estudiantes, 1):
        emisiones.append(create_credential_transaction(
            emisor.address, estudiante.address,
            {"student_name": f"Estudiante ficticio {numero}", "program": "Práctica docente",
             "degree": f"Muestra sin validez académica {numero}", "issue_date": "2025-01-01",
             "credential_type": "DEGREE"},
            emisor.private_key_hex, nonce=numero,
        ))
    _confirmar(cadena, *emisiones)
    ids = [generate_credential_id(tx.sender, tx.recipient, tx.payload) for tx in emisiones]
    _confirmar(cadena, create_revoke_transaction(
        emisor.address, ids[1], "Revocación de práctica", emisor.private_key_hex, nonce=3,
    ))


def generar(salida, origen):
    """Prepara una nueva cadena sin leer bases, configuración ni llaves existentes."""
    origen = origen_docente(origen)
    if salida.exists() or salida.is_symlink():
        raise FileExistsError(f"Ya existe {salida}")
    salida.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".upb-docencia-", dir=salida.parent) as montaje:
        datos = Path(montaje) / "cadena"
        autoridad = Wallet.generate()
        cadena = Blockchain("docencia", str(datos), initial_difficulty=1,
                            authority_address=autoridad.address, chain_id="upb-lab-docencia",
                            transfer_activation_height=2)
        try:
            _muestras(cadena, autoridad)
        finally:
            cadena.close()
        # La vista SQLite de solo lectura funciona sin crear archivos WAL auxiliares.
        with closing(sqlite3.connect(datos / "chain.db")) as base:
            if base.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise RuntimeError("No se pudo preparar el diario de la cadena docente.")
        (datos / "docencia.json").write_text(
            json.dumps({"autoridad": autoridad.address, "origen": origen}) + "\n", encoding="utf-8",
        )
        if salida.exists() or salida.is_symlink():
            raise FileExistsError(f"Ya existe {salida}")
        datos.rename(salida)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--salida", type=Path, required=True, help="Directorio nuevo para la cadena.")
    parser.add_argument("--origen", type=origen_docente, required=True, help="Origen de los QR docentes.")
    args = parser.parse_args()
    try:
        generar(args.salida, args.origen)
    except (OSError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Cadena docente preparada en {args.salida}")


if __name__ == "__main__":
    main()
