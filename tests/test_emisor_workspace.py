"""Flujo de emisión y revocación con la firma real del espacio emisor."""
import json
import subprocess

import pytest

from blockchain.core.commitment import build_disclosure, verify_field
from blockchain.core.wallet import Wallet
from tests.test_billetera import DIR, NODE, PRIV_RAW, RAIZ, necesita_node
from tests.test_credentials_chain import _minar_api, _registrar, client, nodo  # noqa: F401


@necesita_node
def test_recuperacion_de_emision_tras_respuesta_perdida():
    subprocess.run(
        [NODE, "--test", "tests/js/emisor_recuperacion.mjs"],
        cwd=RAIZ, check=True, timeout=30,
    )


def _firmar(**datos):
    javascript = """
import { readFileSync } from 'node:fs';
import { prepararEmision } from './dashboard/static/emisor-workspace.js';
import { buildSignedTx } from './dashboard/static/wallet-core.js';
const data = JSON.parse(readFileSync(0, 'utf8'));
const prepared = data.values ? prepararEmision(data.issuer, data.values) : { transaction: data.fields };
const signed = await buildSignedTx(data.key, { ...prepared.transaction, nonce: data.nonce });
console.log(JSON.stringify({ signed, record: prepared.record }));
"""
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", javascript], cwd=RAIZ, input=json.dumps(datos).encode("utf-8"),
        capture_output=True, check=True, timeout=30,
    )
    return json.loads(result.stdout)


@necesita_node
def test_busqueda_del_emisor_combina_texto_y_estado():
    javascript = """
import assert from 'node:assert/strict';
import { filtrarFilas } from './dashboard/static/emisor-workspace.js';
const filas = [
  {dataset: {id: 'aa11', title: 'analisis', state: 'CONFIRMED'}},
  {dataset: {id: 'bb22', title: 'analisis', state: 'REVOKE_PENDING'}},
];
assert.equal(filtrarFilas(filas, 'ANÁLISIS', 'REVOKE_PENDING'), 1);
assert.deepEqual(filas.map(f => f.hidden), [true, false]);
assert.equal(filtrarFilas(filas, '  AA1 ', ''), 1);
assert.deepEqual(filas.map(f => f.hidden), [false, true]);
assert.equal(filtrarFilas(filas, 'bb2', 'CONFIRMED'), 0);
assert.equal(filtrarFilas(filas, '', ''), 2);
"""
    subprocess.run([NODE, "--input-type=module", "-e", javascript], cwd=RAIZ, check=True, timeout=30)


@necesita_node
@pytest.mark.integration
@pytest.mark.asyncio
async def test_espacio_emisor_firma_emision_y_revocacion_sin_enviar_la_llave_ni_el_nombre(client):
    emisor = Wallet(address=DIR, public_key_hex="", private_key_hex="")
    estudiante = Wallet.generate()
    await _registrar(client, emisor)
    await _minar_api(client)
    assert (await client.get(f"/issuers/{DIR}/budget")).json()["is_issuer"]
    nonce = (await client.get(f"/accounts/{DIR}")).json()["next_nonce"]
    emision = _firmar(key=PRIV_RAW, issuer=DIR, nonce=nonce, values={
        "holder": "María Ñúñez — \"Prueba\" 🌱",
        "recipient": estudiante.address,
        "kind": "CERTIFICATION",
        "date": "2026-11-30",
        "degree": "Análisis de datos",
        "program": "Inteligencia artificial",
    })
    assert "private_key_hex" not in emision["signed"]
    assert "student_name" not in emision["signed"]["payload"]
    record = emision["record"]
    disclosure = build_disclosure(record, ["student_name"])
    assert verify_field(emision["signed"]["payload"]["fields_root"], disclosure["revealed"][0])

    emitted = await client.post("/transactions", json=emision["signed"])
    assert emitted.status_code == 200, emitted.text
    cid = record["credential_id"]
    assert (await client.get(f"/credentials/issuer/{DIR}")).json()["credentials"][0]["credential_id"] == cid
    await _minar_api(client)
    path = f"/credentials/{cid}/history"
    assert (await client.get(path)).json()["status"] == "CONFIRMED"

    nonce = (await client.get(f"/accounts/{DIR}")).json()["next_nonce"]
    revocacion = _firmar(key=PRIV_RAW, nonce=nonce, fields={
        "type": "CREDENTIAL_REVOKE",
        "recipient": "CREDENTIAL_CONTRACT",
        "payload": {"credential_id": cid, "reason": "Corrección administrativa"},
    })
    revoked = await client.post("/transactions", json=revocacion["signed"])
    assert revoked.status_code == 200, revoked.text
    assert (await client.get(path)).json()["pending_revocation"]
    await _minar_api(client)
    assert (await client.get(path)).json()["status"] == "REVOKED"
