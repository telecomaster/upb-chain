"""Firma offline y admisión del alta de emisor por la API."""

import json

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.wallet import Wallet
from scripts import autorizar_emisor
from tests.helpers import make_app


@pytest.fixture
def autoridad(tmp_path, monkeypatch):
    wallet = Wallet.generate()
    monkeypatch.setattr(autorizar_emisor, "GENESIS_AUTHORITY_ADDRESS", wallet.address)
    ruta = tmp_path / "autoridad.json"
    wallet.export(str(ruta))
    return wallet, ruta


def _firmar(ruta, salida, emisor, institucion="UPB", nonce="1"):
    return autorizar_emisor.main([
        "firmar", str(ruta), "--emisor", emisor, "--institucion", institucion,
        "--nonce", nonce, "--salida", str(salida),
    ])


@pytest.mark.asyncio
async def test_firma_offline_admitida_y_confirmada(autoridad, tmp_path, capsys):
    wallet, ruta = autoridad
    emisor = Wallet.generate().address
    salida = tmp_path / "alta.json"
    assert autorizar_emisor.main(["comprobar", str(ruta)]) == 0
    assert capsys.readouterr().out.strip() == f"Billetera válida para la autoridad {wallet.address}."

    app = make_app(tmp_path, autoridad=wallet)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            cuenta = (await cliente.get(f"/accounts/{wallet.address}")).json()
            assert _firmar(ruta, salida, emisor, nonce=str(cuenta["next_nonce"])) == 0
            assert capsys.readouterr() == ("", "")
            original = salida.read_text(encoding="utf-8")
            tx = json.loads(original)
            assert tx["type"] == "ISSUER_REGISTER" and tx["sender"] == wallet.address
            assert tx["recipient"] == emisor and tx["public_key"] == wallet.public_key_hex
            assert tx["payload"] == {"issuer_address": emisor, "institution_code": "UPB"}
            assert wallet.private_key_hex not in original and "private_key" not in original
            assert _firmar(ruta, salida, emisor) == 1
            assert salida.read_text(encoding="utf-8") == original
            assert "ya existe" in capsys.readouterr().err

            respuesta = await cliente.post("/transactions", json=tx)
            assert respuesta.status_code == 200 and respuesta.json()["tx_id"] == tx["tx_id"]
            assert (await cliente.post("/blocks/mine", json={})).status_code == 200
            assert (await cliente.get(f"/issuers/{emisor}/budget")).json()["is_issuer"]
    finally:
        app.state.node.blockchain.close()


def test_billetera_ajena_o_invalida_sin_exponer_llave(autoridad, tmp_path, capsys):
    wallet, ruta = autoridad
    ajena = Wallet.generate()
    candidata = tmp_path / "candidata.json"
    ajena.export(str(candidata))
    assert autorizar_emisor.main(["comprobar", str(candidata)]) == 1
    salida = tmp_path / "alta.json"
    assert _firmar(candidata, salida, wallet.address) == 1
    captura = capsys.readouterr()
    assert not salida.exists() and not captura.out
    assert wallet.address in captura.err
    assert ajena.address not in captura.err and ajena.private_key_hex not in captura.err

    datos = json.loads(ruta.read_text(encoding="utf-8"))
    datos["public_key"] = ajena.public_key_hex
    candidata.write_text(json.dumps(datos), encoding="utf-8")
    assert autorizar_emisor.main(["comprobar", str(candidata)]) == 1
    assert "Metadatos" in capsys.readouterr().err

    candidata.write_text('{"private_key":"SECRETO_DE_PRUEBA"', encoding="utf-8")
    assert autorizar_emisor.main(["comprobar", str(candidata)]) == 1
    assert "SECRETO_DE_PRUEBA" not in capsys.readouterr().err


def test_parametros_invalidos_y_reintento(autoridad, tmp_path, capsys):
    _, ruta = autoridad
    salida = tmp_path / "alta.json"
    emisor = Wallet.generate().address
    assert _firmar(ruta, salida, "direccion incorrecta") == 1
    assert _firmar(ruta, salida, emisor, institucion="INEXISTENTE") == 1
    assert _firmar(ruta, salida, emisor, nonce="0") == 1
    with pytest.raises(SystemExit) as error:
        _firmar(ruta, salida, emisor, nonce="ENTRADA_PRIVADA")
    assert error.value.code == 2
    assert "ENTRADA_PRIVADA" not in capsys.readouterr().err
    assert not salida.exists()
    assert _firmar(ruta, salida, emisor) == 0
    assert salida.is_file()
