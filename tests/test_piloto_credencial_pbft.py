"""Ensayo de credencial sintética en cuatro réplicas PBFT por loopback."""

import io
import json
from importlib.util import find_spec

import pytest
from PIL import Image

from api.app import create_app
from api.cliente_asgi import ClienteASGI
from blockchain.core.wallet import Wallet
from scripts.verificar_prueba import verificar, verificar_certificado
from tests.test_billetera import DIR, PRIV_RAW, necesita_node
from tests.test_emisor_workspace import _firmar
from tests.test_pbft_red import RedPBFT, esperar

pytestmark = pytest.mark.integration


def _comprobar_prueba(cliente, tx_id, altura, replicas):
    respuesta_prueba = cliente.get(f"/tx/{tx_id}/proof")
    respuesta_bloque = cliente.get(f"/blocks/{altura}")
    certificado = cliente.get(f"/blocks/{altura}/certificate")
    assert respuesta_prueba.status_code == respuesta_bloque.status_code == certificado.status_code == 200
    prueba = respuesta_prueba.json()
    bloque = respuesta_bloque.json()
    assert prueba["tx_id"] == tx_id and prueba["block_index"] == altura
    assert not verificar(prueba, bloque, pbft=True)
    ok, motivo = verificar_certificado(certificado.json(), bloque, replicas)
    assert ok, motivo
    return bloque["hash"]


def _certificar(red, tx_id, altura, replicas):
    assert esperar(lambda: all(red.altura(rid) == altura for rid in red.ids), 10)
    hashes = {_comprobar_prueba(cliente, tx_id, altura, replicas) for cliente in red.clientes.values()}
    assert len(hashes) == 1
    return hashes.pop()


@necesita_node
def test_piloto_credencial_pbft(tmp_path):
    origen = "https://verificador-piloto.example"
    autoridad = Wallet.generate()
    red = RedPBFT(tmp_path, autoridad=autoridad, web_profile="academica",
                  verifier_base_url=origen, public_base_url="https://otro-origen.example")
    replicas = json.loads(red.lista.read_text(encoding="utf-8"))["replicas"]
    try:
        red.iniciar(*red.ids)
        administrador = red.clientes["r0"]
        emisor = red.clientes["r1"]
        verificador = red.clientes["r2"]
        assert emisor.get("/emisor").status_code == 200
        registro = administrador.post("/credentials/issuers", json={
            "issuer_address": DIR, "institution_code": "UPB",
        })
        assert registro.status_code == 200, registro.text
        _certificar(red, registro.json()["tx_id"], 1, replicas)

        titular = "Titular sintético del piloto"
        emision = _firmar(key=PRIV_RAW, issuer=DIR,
                          nonce=emisor.get(f"/accounts/{DIR}").json()["next_nonce"],
                          values={"holder": titular, "recipient": Wallet.generate().address,
                                  "kind": "CERTIFICATION", "date": "2026-06-10",
                                  "degree": "Diploma de ensayo", "program": "Programa sintético"})
        assert "private_key_hex" not in emision["signed"]
        assert titular not in json.dumps(emision["signed"], ensure_ascii=False)
        recibo = emisor.post("/transactions", json=emision["signed"])
        assert recibo.status_code == 200, recibo.text
        _certificar(red, recibo.json()["tx_id"], 2, replicas)

        cid = emision["record"]["credential_id"]
        ruta = f"/verify/{cid}"
        qr = emisor.get(f"/credentials/{cid}/qr")
        assert qr.status_code == 200 and qr.headers["content-type"] == "image/png"
        with Image.open(io.BytesIO(qr.content)) as imagen:
            assert imagen.format == "PNG"
            if find_spec("zxingcpp"):
                import zxingcpp

                lectura = zxingcpp.read_barcode(imagen)
                assert lectura and lectura.text == origen + ruta
                print(f"QR decodificado: {lectura.text}")
        manual = verificador.get(f"/verify?id={cid}", follow_redirects=False)
        assert manual.status_code == 303 and manual.headers["location"] == ruta
        valida = verificador.get(ruta)
        assert valida.status_code == 200 and "VÁLIDA" in valida.text and titular not in valida.text
        publica = f"/public/credentials/verify/{cid}"
        for cliente in red.clientes.values():
            assert cliente.get(publica).json()["status"] == "CONFIRMED"

        revocacion = _firmar(key=PRIV_RAW,
                              nonce=emisor.get(f"/accounts/{DIR}").json()["next_nonce"],
                              fields={"type": "CREDENTIAL_REVOKE", "recipient": "CREDENTIAL_CONTRACT",
                                      "payload": {"credential_id": cid, "reason": "Ensayo sintético"}})
        recibo = emisor.post("/transactions", json=revocacion["signed"])
        assert recibo.status_code == 200, recibo.text
        tx_revocacion = recibo.json()["tx_id"]
        hash_revocacion = _certificar(red, tx_revocacion, 3, replicas)
        revocada = verificador.get(ruta)
        assert revocada.status_code == 200 and "REVOCADA" in revocada.text
        for cliente in red.clientes.values():
            assert cliente.get(publica).json()["status"] == "REVOKED"
    finally:
        red.cerrar()
        for app in red.apps.values():
            app.state.node.blockchain.close()

    replica = create_app(red.nodo("r3").settings, authority_address=autoridad.address)
    try:
        with ClienteASGI(replica) as cliente:
            assert cliente.get(publica).json()["status"] == "REVOKED"
            assert _comprobar_prueba(cliente, tx_revocacion, 3, replicas) == hash_revocacion
    finally:
        replica.state.node.blockchain.close()
