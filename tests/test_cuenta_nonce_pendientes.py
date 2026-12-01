"""P0-9: la consulta de cuenta lee los nonces pendientes sin serializar TXs."""
import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.transaction import Transaction, create_vote_transaction
from blockchain.core.wallet import Wallet
from tests.helpers import make_app


async def _enviar_voto(cliente, billetera, nonce):
    tx = create_vote_transaction(
        billetera.address, f"nonce-cuenta-{nonce}", "A", billetera.private_key_hex, nonce=nonce,
    )
    respuesta = await cliente.post("/transactions", json=tx.to_dict())
    assert respuesta.status_code == 200, respuesta.text
    return tx.tx_id


async def _minar(cliente, tx_ids):
    respuesta = await cliente.post("/blocks/mine")
    assert respuesta.status_code == 200, respuesta.text
    assert [tx["tx_id"] for tx in respuesta.json()["block"]["transactions"]] == tx_ids


async def _consultar(cliente, billetera, *, altura, confirmado, siguiente):
    respuesta = await cliente.get(f"/accounts/{billetera.address}")
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json() == {
        "address": billetera.address,
        "balance": 0,
        "height": altura,
        "nonce": confirmado,
        "next_nonce": siguiente,
    }


@pytest.mark.integration
@pytest.mark.asyncio
async def test_cuenta_lee_nonces_sin_serializar_transacciones_pendientes(tmp_path, monkeypatch):
    app = make_app(tmp_path, "nonces", consensus="pow", peers=[], admin_api_key="")
    titular, ajena = Wallet.generate(), Wallet.generate()
    otros = [Wallet.generate() for _ in range(3)]
    conversiones = 0
    convertir = Transaction.to_dict

    def observar(tx):
        nonlocal conversiones
        conversiones += 1
        return convertir(tx)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            confirmada = await _enviar_voto(cliente, titular, 1)
            await _minar(cliente, [confirmada])

            pendientes = [
                await _enviar_voto(cliente, billetera, nonce)
                for billetera, nonce in (
                    (otros[0], 1), (titular, 2), (otros[1], 1), (titular, 3), (otros[2], 1),
                )
            ]
            with monkeypatch.context() as lecturas:
                lecturas.setattr(Transaction, "to_dict", observar)
                await _consultar(cliente, titular, altura=1, confirmado=1, siguiente=4)
                await _consultar(cliente, ajena, altura=1, confirmado=0, siguiente=1)

            await _minar(cliente, pendientes)
            await _consultar(cliente, titular, altura=2, confirmado=3, siguiente=4)

        assert not conversiones, (
            f"Dos lecturas con {len(pendientes)} TXs pendientes hicieron "
            f"{conversiones} conversiones"
        )
    finally:
        app.state.node.blockchain.close()
