"""Seguimiento por ID de una transferencia firmada desde la billetera (P1-12)."""
import pytest
from fastapi.testclient import TestClient

from blockchain.core import merkle
from blockchain.core.transaction import create_transfer_transaction
from blockchain.core.wallet import Wallet
from tests.helpers import make_app


@pytest.mark.integration
def test_seguir_transferencia_desde_el_envio_hasta_su_prueba(tmp_path):
    autoridad, origen, destino = (Wallet.generate() for _ in range(3))
    app = make_app(tmp_path, autoridad=autoridad)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 5000)) as cliente:
        saldo = cliente.post("/tokens/mint", json={"recipient": origen.address, "amount": 5})
        saldo.raise_for_status()
        cliente.post("/blocks/mine", json={}).raise_for_status()

        tx = create_transfer_transaction(
            origen.address, destino.address, 2, origen.private_key_hex,
            nonce=cliente.get(f"/accounts/{origen.address}").json()["next_nonce"],
            network_id=cliente.get("/health").json()["transfer_network_id"],
        )
        ruta = f"/transactions/{tx.tx_id}/status"
        assert cliente.get(ruta).status_code == 404

        envio = cliente.post("/transactions", json=tx.to_dict())
        envio.raise_for_status()
        tx_id = envio.json()["tx_id"]
        assert tx_id == tx.tx_id
        pendiente = cliente.get(ruta)
        pendiente.raise_for_status()
        assert pendiente.json() == {
            "tx_id": tx_id, "status": "pending", "block": None, "proof_url": None,
        }

        minado = cliente.post("/blocks/mine", json={})
        minado.raise_for_status()
        bloque = minado.json()["block"]
        confirmado = cliente.get(ruta)
        confirmado.raise_for_status()
        assert confirmado.json() == {
            "tx_id": tx_id, "status": "confirmed", "block": bloque["header"]["index"],
            "proof_url": f"/tx/{tx_id}/proof",
        }
        respuesta = cliente.get(confirmado.json()["proof_url"])
        respuesta.raise_for_status()
        prueba = respuesta.json()
        assert prueba["tx_id"] == tx_id
        assert prueba["block_hash"] == bloque["hash"]
        assert prueba["leaf"] == merkle.leaf_hash(tx.to_dict())
        assert merkle.verify_proof(prueba["leaf"], prueba["proof"], bloque["header"]["merkle_root"])
