"""Reglas de admisión, activación por altura y reproducción de transferencias antiguas."""
import pytest
from fastapi.testclient import TestClient

from blockchain.core.transaction import Transaction, TransactionType, create_mint_transaction
from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_and_add, mine_candidate


def transferencia(origen, destino, nonce, **campos):
    tx = Transaction(TransactionType.TOKEN_TRANSFER, origen.address, destino,
                     {"amount": 1, **campos}, nonce=nonce)
    tx.sign(origen.private_key_hex)
    return tx


@pytest.mark.parametrize("modo", ["fast", "full"])
def test_historial_anterior_y_activacion_en_el_bloque_siguiente(tmp_path, modo):
    autoridad, ana, beto = (Wallet.generate() for _ in range(3))
    def abrir():
        return make_app(tmp_path, autoridad=autoridad, chain_id="campus",
                        transfer_activation_height=2, snapshot_interval=1, revalidate_on_start=modo)
    app = abrir()
    bc = app.state.node.blockchain
    antigua = transferencia(ana, "destino-historico", 1, network_id="metadato histórico sin semántica")
    assert not bc.add_transaction(antigua)[0]
    mint = create_mint_transaction(autoridad.address, ana.address, 9, autoridad.private_key_hex, nonce=1)
    assert mine_and_add(bc, [mint, antigua])[0]
    bloque = bc.last_block.to_dict()
    bc = abrir().state.node.blockchain
    assert bc.last_block.to_dict() == bloque
    assert bc.accounts.balance_of("destino-historico") == 1
    for tx in [transferencia(ana, beto.address, 2),
               transferencia(ana, beto.address, 2, network_id="otra:pow"),
               transferencia(ana, beto.address.lower(), 2, network_id="campus:pow")]:
        assert not bc.add_transaction(tx)[0]
        assert not bc.add_block(mine_candidate(bc, [tx]))[0]
    valida = transferencia(ana, beto.address, 2, network_id="campus:pow")
    assert bc.add_transaction(valida)[0]
    assert mine_and_add(bc, [valida])[0]
    assert abrir().state.node.blockchain.accounts.balance_of(beto.address) == 1
    with pytest.raises(ValueError, match="Red de transferencia"):
        make_app(tmp_path, autoridad=autoridad, chain_id="otra", transfer_activation_height=2,
                 snapshot_interval=1, revalidate_on_start=modo)


def test_pares_con_otro_dominio_o_altura_no_se_conectan(tmp_path):
    red = make_app(tmp_path, "a", chain_id="red-a").state.node.p2p
    for otro in [make_app(tmp_path, "b", chain_id="red-b"),
                 make_app(tmp_path, "c", chain_id="red-a", transfer_activation_height=7)]:
        par = otro.state.node.p2p
        assert red._incompatible(par._status())
        assert par._incompatible(red._status())
    anterior = red._status()
    del anterior["transfer_activation_height"]
    assert red._incompatible(anterior)
    assert red._incompatible(red._status()) is None


def test_api_firma_red_y_rechaza_reuso_en_otra_red(tmp_path):
    autoridad, ana, beto = (Wallet.generate() for _ in range(3))
    apps = [make_app(tmp_path, nombre, autoridad=autoridad, chain_id=nombre)
            for nombre in ("uno", "dos")]
    for app in apps:
        assert mine_and_add(app.state.node.blockchain, [create_mint_transaction(
            autoridad.address, ana.address, 9, autoridad.private_key_hex, nonce=1)])[0]
    with TestClient(apps[0]) as uno, TestClient(apps[1]) as dos:
        assert uno.get("/health").json()["transfer_network_id"] == "uno:pow"
        req = dict(sender=ana.address, recipient=beto.address, amount=1, private_key_hex=ana.private_key_hex)
        assert uno.post("/tokens/transfer", json={**req, "recipient": "UPB123"}).status_code == 400
        assert uno.post("/tokens/transfer", json=req).status_code == 200
        tx, = uno.get("/transactions/pending").json()["transactions"]
        assert tx["payload"]["network_id"] == "uno:pow"
        assert dos.post("/transactions", json=tx).status_code == 400
        tx["payload"]["network_id"] = "dos:pow"
        assert dos.post("/transactions", json=tx).status_code == 400
