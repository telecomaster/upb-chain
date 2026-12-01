"""El listado por emisor acota el trabajo sobre las transacciones pendientes."""
from collections import Counter

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.contracts import credential
from blockchain.core.transaction import (
    create_credential_transaction,
    create_issuer_register_transaction,
    create_revoke_transaction,
    create_vote_transaction,
)
from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_and_add


def _admitir(cadena, transaccion):
    ok, motivo = cadena.add_transaction(transaccion)
    assert ok, motivo


def _confirmar(cadena):
    ok, motivo = mine_and_add(cadena)
    assert ok, motivo


def _emitir(cadena, emisor, alumno, nonce, expirada=False):
    datos = {
        "student_name": "Estudiante de prueba",
        "program": "IA",
        "degree": f"Licenciatura {nonce}",
        "issue_date": "2000-01-02",
        "credential_type": "DEGREE",
    }
    if expirada:
        datos["expiry_date"] = "2000-01-03"
    transaccion = create_credential_transaction(
        emisor.address, alumno.address, datos, emisor.private_key_hex, nonce=nonce,
    )
    _admitir(cadena, transaccion)
    return credential.credential_id_of_tx(transaccion.to_dict()), transaccion.tx_id


@pytest.mark.integration
@pytest.mark.asyncio
async def test_listado_emisor_no_recorre_el_mempool_por_credencial(tmp_path, monkeypatch):
    autoridad = Wallet.generate()
    emisor = Wallet.generate()
    otro_emisor = Wallet.generate()
    alumno = Wallet.generate()
    app = make_app(tmp_path, autoridad=autoridad, consensus="pow", peers=[], mempool_max=24)
    cadena = app.state.node.blockchain

    try:
        for nonce, billetera in enumerate((emisor, otro_emisor), 1):
            _admitir(cadena, create_issuer_register_transaction(
                autoridad.address, billetera.address, "UPB", autoridad.private_key_hex, nonce=nonce,
            ))
        _confirmar(cadena)
        confirmadas = [
            _emitir(cadena, emisor, alumno, nonce, expirada=(nonce == 3))
            for nonce in range(1, 13)
        ]
        _confirmar(cadena)
        revocada = create_revoke_transaction(
            emisor.address, confirmadas[1][0], "Corrección confirmada", emisor.private_key_hex,
            nonce=13,
        )
        _admitir(cadena, revocada)
        _confirmar(cadena)

        pendientes = [_emitir(cadena, emisor, alumno, nonce) for nonce in range(14, 18)]
        for nonce in (1, 2):
            _emitir(cadena, otro_emisor, alumno, nonce)
        votos = [
            create_vote_transaction(
                alumno.address, f"listado-emisor-{nonce}", "A", alumno.private_key_hex, nonce=nonce,
            )
            for nonce in range(1, 13)
        ]
        for voto in votos:
            _admitir(cadena, voto)
        # La autoridad puede revocar una credencial aunque no sea su emisor.
        _admitir(cadena, create_revoke_transaction(
            autoridad.address, confirmadas[0][0], "Corrección pendiente", autoridad.private_key_hex,
            nonce=3,
        ))
        assert len(cadena.mempool) == 19
        clasificar = credential.tx_type_of
        lecturas = Counter()

        def contar(tx):
            lecturas[tx["tx_id"]] += 1
            return clasificar(tx)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as cliente:
            with monkeypatch.context() as observador:
                observador.setattr(credential, "tx_type_of", contar)
                respuesta = await cliente.get(f"/credentials/issuer/{emisor.address}")

        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        filas = cuerpo["credentials"]
        assert cuerpo == {"issuer_address": emisor.address, "count": 16, "credentials": filas}
        assert [(fila["credential_id"], fila["tx_id"]) for fila in filas] == confirmadas + pendientes
        assert [fila["status"] for fila in filas] == [
            "CONFIRMED", "REVOKED", "EXPIRED", *(["CONFIRMED"] * 9), *(["PENDING"] * 4),
        ]
        assert [fila["pending_revocation"] for fila in filas] == [True] + [False] * 15
        assert all(fila["block_index"] == 2 and fila["confirmations"] == 2 for fila in filas[:12])
        assert filas[1]["revocation_block"] == 3
        assert filas[1]["revocation_tx"] == revocada.tx_id
        assert all(fila["status"] == "PENDING" and fila["issuer_address"] is None
                   and fila["block_index"] is None and fila["confirmations"] == 0
                   for fila in filas[12:])
        assert all(not ({"student_name", "grade", "metadata"} & fila.keys()) for fila in filas)

        assert max(lecturas[voto.tx_id] for voto in votos) <= 1
        # El índice admite repasar las emisiones y las revocaciones pertinentes.
        assert sum(lecturas.values()) <= 19 + 2 * 7
    finally:
        cadena.close()
