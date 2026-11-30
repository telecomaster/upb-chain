"""Ensaya la migración de anchors.attempts y la recuperación de chain.db PBFT.

Uso: python scripts/ensayar_recuperacion.py. Todo ocurre en un directorio
temporal. La autoridad y las cuatro réplicas son sintéticas; los certificados
se firman en memoria. La reversión recupera los datos y el esquema anteriores
a la migración. El replay se ejecuta con el código actual.
"""
import sqlite3
import sys
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from blockchain.consensus.pbft import COMMIT, ReplicaSet, sign_message
from blockchain.core.chain import Blockchain
from blockchain.core.transaction import create_mint_transaction
from blockchain.core.wallet import Wallet


def comprobar(condicion, mensaje):
    if not condicion:
        raise RuntimeError(mensaje)


def copiar_base(origen, destino):
    """La API backup incluye las transacciones confirmadas que siguen en el WAL."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(origen.as_uri() + "?mode=ro", uri=True)) as lectura:
        with closing(sqlite3.connect(destino)) as escritura:
            lectura.backup(escritura)


def emitir(cadena, autoridad, beneficiario, firmantes):
    altura = cadena.height + 1
    tx = create_mint_transaction(autoridad.address, beneficiario, 7,
                                 autoridad.private_key_hex, nonce=altura)
    ok, motivo = cadena.add_transaction(tx)
    comprobar(ok, motivo)
    bloque = cadena.create_candidate_block()
    campos = {"seq": altura, "digest": bloque.hash, "view": 0}
    votos = [sign_message({"type": COMMIT, "replica": rid, **campos}, llave.private_key_hex)
             for rid, llave in list(firmantes.items())[:cadena.replica_set.quorum]]
    ok, motivo = cadena.add_block(bloque, {**campos, "commits": votos})
    comprobar(ok, motivo)


def estado(cadena, autoridad, beneficiario, altura):
    comprobar(cadena.height == altura, "Altura inesperada")
    comprobar(cadena.accounts.nonce_of(autoridad) == altura, "Nonce de la autoridad incorrecto")
    comprobar(cadena.accounts.balance_of(beneficiario) == 7 * altura, "Saldo emitido incorrecto")
    comprobar(set(cadena.certificates) == set(range(1, altura + 1)), "Alturas sin certificado")
    for bloque in cadena.chain[1:]:
        ok, motivo = cadena.check_certificate(bloque, cadena.certificates[bloque.header.index])
        comprobar(ok, motivo)
    return deepcopy((cadena.last_block.hash, cadena.accounts, cadena.certificates))


def ensayar(raiz):
    autoridad = Wallet.generate()
    beneficiario = Wallet.generate().address
    firmantes = {f"r{i}": Wallet.generate() for i in range(4)}
    replicas = ReplicaSet.from_list([
        {"id": rid, "public_key": llave.public_key_hex, "address": "localhost:1"}
        for rid, llave in firmantes.items()
    ])

    def abrir(base, modo="fast"):
        return closing(Blockchain("ensayo", str(base.parent), consensus="pbft",
                                  replica_set=replicas, snapshot_interval=2,
                                  authority_address=autoridad.address, revalidate_on_start=modo))

    def observar(cadena, altura):
        return estado(cadena, autoridad.address, beneficiario, altura)

    anterior = raiz / "respaldo-anterior" / "chain.db"
    trabajo = raiz / "actualizacion" / "chain.db"
    restaurada = raiz / "restauracion" / "chain.db"
    with abrir(raiz / "origen" / "chain.db") as cadena:
        for _ in range(3):
            emitir(cadena, autoridad, beneficiario, firmantes)
        previo = observar(cadena, 3)
        cadena.store.put_anchor(3, cadena.last_block.hash, "ensayo.invalid", 1, b"ensayo", "pending")
        anclajes = cadena.store.anchors()
        copiar_base(cadena.store.path, anterior)

    # Reconstruye el esquema admitido anterior sólo en la copia sintética.
    with closing(sqlite3.connect(anterior)) as db:
        db.execute("ALTER TABLE anchors DROP COLUMN attempts")
        db.commit()
    copiar_base(anterior, trabajo)
    with abrir(trabajo) as cadena:
        comprobar(cadena.replayed_on_start == 1, "Se esperaba la foto de altura 2 y un bloque posterior")
        comprobar(observar(cadena, 3) == previo, "La migración cambió el historial")
        comprobar(cadena.store.anchors() == anclajes, "La migración cambió el anclaje previo")
        print("Migración verificada con foto de altura 2 y reproducción hasta altura 3.")
        emitir(cadena, autoridad, beneficiario, firmantes)
        posterior = observar(cadena, 4)
        comprobar(posterior[0] != previo[0], "La punta no avanzó")
        copiar_base(trabajo, restaurada)

    with abrir(restaurada, "full") as cadena:
        comprobar(cadena.replayed_on_start == 4, "La restauración requiere replay completo")
        comprobar(observar(cadena, 4) == posterior, "La restauración cambió la cadena avanzada")
        comprobar(cadena.store.anchors() == anclajes, "Anclaje perdido al restaurar")
        print("Restauración verificada con cuatro bloques y sus certificados PBFT.")

    # Con la base de trabajo cerrada, volver al respaldo previo incluso en el esquema.
    copiar_base(anterior, trabajo)
    with closing(sqlite3.connect(trabajo)) as db:
        columnas = {fila[1] for fila in db.execute("PRAGMA table_info(anchors)")}
        comprobar("status" in columnas and "attempts" not in columnas, "Esquema anterior no recuperado")
    with abrir(trabajo, "full") as cadena:
        comprobar(cadena.replayed_on_start == 3, "Reproducción incompleta tras la reversión")
        comprobar(observar(cadena, 3) == previo, "La reversión cambió el historial previo")
        comprobar(cadena.store.anchors() == anclajes, "Anclaje perdido al revertir")
        print("Reversión verificada al esquema anterior y a la punta certificada de altura 3.")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="upb-recuperacion-") as directorio:
        ensayar(Path(directorio))
