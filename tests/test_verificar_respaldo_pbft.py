"""Verifica respaldos PBFT sintéticos desde la CLI, sin abrir un nodo."""
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from blockchain.consensus.pbft import COMMIT, ReplicaSet, sign_message
from blockchain.contracts.credential import credential_id_of_tx
from blockchain.core.chain import Blockchain
from blockchain.core.transaction import (
    create_credential_transaction,
    create_issuer_register_transaction,
    create_revoke_transaction,
)
from blockchain.core.wallet import Wallet
from scripts.ensayar_recuperacion import copiar_base


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verificar_respaldo_pbft.py"


def _sha256(ruta):
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def _escribir_json(ruta, valor):
    ruta.write_text(json.dumps(valor), encoding="utf-8")


def _confirmar(cadena, transaccion, firmantes):
    ok, motivo = cadena.add_transaction(transaccion)
    assert ok, motivo
    bloque = cadena.create_candidate_block()
    campos = {"seq": bloque.header.index, "digest": bloque.hash, "view": 0}
    votos = [
        sign_message({"type": COMMIT, "replica": rid, **campos}, billetera.private_key_hex)
        for rid, billetera in list(firmantes.items())[:cadena.replica_set.quorum]
    ]
    ok, motivo = cadena.add_block(bloque, {**campos, "commits": votos})
    assert ok, motivo


@pytest.fixture(scope="module")
def respaldo_sintetico(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("verificador_pbft")
    respaldo = raiz / "respaldo"
    respaldo.mkdir()
    firmantes = {f"node_{i}": Wallet.generate() for i in range(1, 5)}
    miembros = [
        {"id": rid, "public_key": billetera.public_key_hex, "address": f"localhost:{8010 + i}"}
        for i, (rid, billetera) in enumerate(firmantes.items())
    ]
    opciones = {
        "node_id": "node_1",
        "chain_id": "upb",
        "consensus": "pbft",
        "transfer_activation_height": 3,
        "mining_difficulty": 16,
        "snapshot_interval": 2,
        "revalidate_on_start": "full",
    }
    _escribir_json(respaldo / "replicas.json", {"replicas": miembros})
    _escribir_json(respaldo / "restauracion.json", opciones)

    autoridad, emisor, estudiante = [Wallet.generate() for _ in range(3)]
    alta = create_issuer_register_transaction(
        autoridad.address, emisor.address, "UPB", autoridad.private_key_hex, nonce=1,
    )
    emision = create_credential_transaction(
        emisor.address, estudiante.address,
        {
            "degree": "Diploma de ensayo", "issue_date": "2026-06-10", "student_name": "Titular ficticio",
            "program": "Informática", "credential_type": "DEGREE",
        },
        emisor.private_key_hex, nonce=1,
    )
    credencial = credential_id_of_tx(emision.to_dict())
    revocacion = create_revoke_transaction(
        emisor.address, credencial, "Ensayo de restauración", emisor.private_key_hex, nonce=2,
    )
    with closing(Blockchain(
        "node_1", str(raiz / "origen"), consensus="pbft", replica_set=ReplicaSet.from_list(miembros),
        authority_address=autoridad.address, snapshot_interval=2, chain_id="upb",
        transfer_activation_height=3,
    )) as cadena:
        for transaccion in (alta, emision, revocacion):
            _confirmar(cadena, transaccion, firmantes)
        assert cadena.contract_state("credentials").credential_status(credencial, cadena.height)["status"] == "REVOKED"
        copiar_base(cadena.store.path, respaldo / "chain.db")
        genesis = cadena.chain[0].hash
        punta = cadena.last_block.hash
        altura = cadena.height

    _escribir_json(respaldo / "checkpoint.json", {
        "format_version": 1,
        "node_id": "node_1",
        "height": altura,
        "backup_file": "node_1.zip.dpapi",
        "backup_encrypted_sha256": "e" * 64,
        "backup_zip_sha256": "d" * 64,
        "chain_db_sha256": _sha256(respaldo / "chain.db"),
        "replicas_sha256": _sha256(respaldo / "replicas.json"),
        "genesis_hash": genesis,
        "tip_hash": punta,
        "sources": {},
    })
    argumentos = {
        "sha256-manifiesto": _sha256(respaldo / "replicas.json"),
        "genesis": genesis,
        "altura": str(altura),
        "punta": punta,
        "chain-id": "upb",
        "activacion-transferencias": "3",
        "dificultad": "16",
        "intervalo-fotos": "2",
        "autoridad": autoridad.address,
        "credencial": credencial,
        "estado": "REVOKED",
        "tx-alta": alta.tx_id,
        "tx-emision": emision.tx_id,
        "tx-revocacion": revocacion.tx_id,
    }
    return respaldo, argumentos


@pytest.fixture
def paquete(tmp_path, respaldo_sintetico):
    origen, argumentos = respaldo_sintetico
    ruta = tmp_path / "respaldo"
    shutil.copytree(origen, ruta)
    return ruta, argumentos.copy()


def _ejecutar(tmp_path, ruta, argumentos):
    # El arranque normal del código no debe consultar ni tocar datos del operador.
    datos = tmp_path / "datos_del_nodo"
    datos.mkdir()
    centinela = datos / "chain.json"
    centinela.write_bytes(b'{"centinela": true}')
    temporales = tmp_path / "temporales"
    temporales.mkdir()
    entorno = {
        **os.environ, "DATA_DIR": str(datos), "PYTHONIOENCODING": "utf-8",
        "TMPDIR": str(temporales), "TEMP": str(temporales), "TMP": str(temporales),
    }
    orden = [sys.executable, str(SCRIPT), str(ruta)]
    for clave, valor in argumentos.items():
        orden.extend([f"--{clave}", valor])
    resultado = subprocess.run(orden, cwd=tmp_path, env=entorno, capture_output=True,
                               encoding="utf-8", timeout=30)
    assert centinela.read_bytes() == b'{"centinela": true}'
    assert list(datos.iterdir()) == [centinela]
    assert list(temporales.iterdir()) == []
    return resultado


def _actualizar_checkpoint(ruta, cambios):
    archivo = ruta / "checkpoint.json"
    contenido = json.loads(archivo.read_text(encoding="utf-8"))
    contenido.update(cambios)
    _escribir_json(archivo, contenido)


def test_verifica_respaldo_revocado_sin_escribir_en_origen(tmp_path, paquete):
    ruta, argumentos = paquete
    archivos = list(ruta.iterdir())
    original = {archivo.name: (archivo.read_bytes(), archivo.stat().st_mtime_ns) for archivo in archivos}
    for archivo in archivos:
        archivo.chmod(stat.S_IREAD)
    try:
        resultado = _ejecutar(tmp_path, ruta, argumentos)
        assert resultado.returncode == 0, resultado.stderr
        assert json.loads(resultado.stdout) == {
            "altura": int(argumentos["altura"]),
            "genesis": argumentos["genesis"],
            "punta": argumentos["punta"],
            "certificados_verificados": int(argumentos["altura"]),
            "pruebas_merkle_verificadas": 3,
            "estado_esperado": "REVOKED",
            "estado_observado": "REVOKED",
        }
        assert {archivo.name: (archivo.read_bytes(), archivo.stat().st_mtime_ns)
                for archivo in ruta.iterdir()} == original
    finally:
        for archivo in archivos:
            archivo.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_verifica_archivos_zip_separados(tmp_path, paquete):
    ruta, argumentos = paquete
    base = tmp_path / "base.zip"
    metadatos = tmp_path / "metadatos.zip"
    cifrado = tmp_path / "node_1.zip.dpapi"
    cifrado.write_bytes(b"Copia cifrada ficticia para cotejar el SHA-256.")
    with ZipFile(base, "w") as zip_base:
        zip_base.write(ruta / "chain.db", "chain.db")
    _actualizar_checkpoint(ruta, {
        "backup_zip_sha256": _sha256(base), "backup_encrypted_sha256": _sha256(cifrado),
    })
    with ZipFile(metadatos, "w") as zip_metadatos:
        for nombre in ("replicas.json", "restauracion.json", "checkpoint.json"):
            zip_metadatos.write(ruta / nombre, nombre)
    argumentos.update({"respaldo-base": str(base), "base-cifrada": str(cifrado)})
    original = {archivo: _sha256(archivo) for archivo in (base, metadatos, cifrado)}

    resultado = _ejecutar(tmp_path, metadatos, argumentos)
    assert resultado.returncode == 0, resultado.stderr
    assert json.loads(resultado.stdout)["estado_observado"] == "REVOKED"
    assert {archivo: _sha256(archivo) for archivo in original} == original


@pytest.mark.parametrize("formato", ["directorio", "zip"])
@pytest.mark.parametrize("nombre", ["chain.db", "restauracion.json"])
def test_rechaza_entradas_grandes_sin_escribir_en_origen(tmp_path, paquete, formato, nombre):
    ruta, argumentos = paquete
    limite = 1024 * 1024
    entrada = ruta / nombre
    entrada.write_bytes(entrada.read_bytes().ljust(limite + 1, b" "))
    argumentos["max-base-mib"] = "1"

    origen = ruta
    if formato == "zip":
        origen = tmp_path / "respaldo.zip"
        with ZipFile(origen, "w", compression=ZIP_DEFLATED) as zip_:
            for archivo in ruta.iterdir():
                zip_.write(archivo, archivo.name)
        assert origen.stat().st_size < limite
    archivos = list(origen.iterdir()) if formato == "directorio" else [origen]
    original = {archivo: (_sha256(archivo), archivo.stat().st_mtime_ns) for archivo in archivos}

    resultado = _ejecutar(tmp_path, origen, argumentos)
    assert resultado.returncode != 0, resultado.stdout
    assert not resultado.stdout
    assert "límite" in resultado.stderr
    if formato == "directorio":
        assert set(origen.iterdir()) == set(original)
    assert {archivo: (_sha256(archivo), archivo.stat().st_mtime_ns) for archivo in archivos} == original


@pytest.mark.parametrize(("caso", "diagnostico"), [
    ("manifiesto", "SHA-256 del manifiesto"),
    ("checkpoint", "Metadatos del punto de control"),
    ("cadena", "reproducir la cadena PBFT"),
    ("estado", "observado REVOKED"),
    ("tx-emision", "Tipo o prueba Merkle"),
])
def test_rechaza_respaldo_o_referencia_incoherente(tmp_path, paquete, caso, diagnostico):
    ruta, argumentos = paquete
    if caso == "manifiesto":
        manifiesto = ruta / "replicas.json"
        manifiesto.write_bytes(manifiesto.read_bytes() + b"\n")
        _actualizar_checkpoint(ruta, {"replicas_sha256": _sha256(manifiesto)})
    elif caso == "checkpoint":
        _actualizar_checkpoint(ruta, {"tip_hash": "0" * 64})
    elif caso == "cadena":
        base = ruta / "chain.db"
        with closing(sqlite3.connect(base)) as conexion:
            conexion.execute("DELETE FROM certificates WHERE height = 1")
            conexion.commit()
        # El manifiesto concuerda con los bytes, pero la primera altura perdió su certificado.
        _actualizar_checkpoint(ruta, {"chain_db_sha256": _sha256(base)})
    elif caso == "estado":
        argumentos["estado"] = "CONFIRMED"
        argumentos.pop("tx-revocacion")
    else:
        argumentos["tx-emision"] = argumentos["tx-alta"]

    resultado = _ejecutar(tmp_path, ruta, argumentos)
    assert resultado.returncode != 0, resultado.stdout
    assert not resultado.stdout
    assert diagnostico in resultado.stderr
    assert "Traceback" not in resultado.stderr
    assert str(ruta) not in resultado.stderr
