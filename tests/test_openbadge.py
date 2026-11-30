"""Emisión de un diploma sintético con el flujo público del nodo y firma Open Badges."""
import base64
import json

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt
import pytest

from blockchain.core.wallet import Wallet
from scripts import emitir_openbadge
from tests.test_credentials_chain import _datos, _emitir, _minar_api, _registrar, _revocar, client, nodo


@pytest.mark.integration
async def test_diploma_ob3(client, nodo, tmp_path, monkeypatch):
    emisor, estudiante = Wallet.generate(), Wallet.generate()
    await _registrar(client, emisor)
    datos = _datos(degree="Diploma UPB de prueba", program="Programa sintético de informática",
                   issue_date="2026-06-10T08:30:00-04:00", expiry_date="2099-04-01",
                   grade="NOTA-PRIVADA", student_name="PERSONA-PRIVADA")
    respuesta = await _emitir(client, emisor, estudiante, datos)
    cid = respuesta.json()["credential_id"]
    await _minar_api(client)
    diploma = (await client.get(f"/credentials/{cid}/diploma")).json()
    archivo = tmp_path / "diploma.json"
    archivo.write_text(json.dumps(diploma), encoding="utf-8")
    estado = (await client.get(f"/credentials/verify/{cid}")).json()

    def consultar(ruta):
        assert ruta == f"/credentials/verify/{cid}"
        return estado

    monkeypatch.setattr(emitir_openbadge, "fetch_http", lambda nodo: consultar)
    llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = tmp_path / "emisor.pem"
    pem.write_bytes(llave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    salida = tmp_path / "muestra.jwt"
    args = [str(archivo), str(salida), "--emisor", emisor.address, "--llave", str(pem),
            "--perfil", "https://upb.example/issuer", "--base-publica", "https://upb.example",
            "--nodo", "http://127.0.0.1"]
    assert emitir_openbadge.main(args) == 0
    token = salida.read_text(encoding="utf-8")
    cabecera = jwt.get_unverified_header(token)
    assert set(cabecera["jwk"]) == {"kty", "key_ops", "n", "e"}
    claims = jwt.decode(token, llave.public_key(), algorithms=["RS256"])
    assert claims["iss"] == claims["issuer"]["id"] and claims["jti"] == claims["id"]
    assert claims["sub"] == claims["credentialSubject"]["id"] and claims["sub"].endswith(estudiante.address)
    assert claims["name"] == datos["degree"]
    assert claims["validFrom"] == "2026-06-10T12:30:00Z" and claims["nbf"] == 1781094600
    assert claims["validUntil"] == "2099-04-01T00:00:00Z" and "exp" in claims
    assert all(s not in json.dumps(claims) for s in ("grade", "NOTA-PRIVADA", "PERSONA-PRIVADA"))
    cab, _, firma = token.split(".")
    claims["name"] = "Otro diploma"
    falso = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(f"{cab}.{falso}.{firma}", llave.public_key(), algorithms=["RS256"])
    otra = tmp_path / "con-perfil.jwt"
    assert emitir_openbadge.main([args[0], str(otra), *args[2:], "--kid",
                                  "https://upb.example/keys/rsa-01"]) == 0
    con_perfil = otra.read_text(encoding="utf-8")
    assert jwt.get_unverified_header(con_perfil)["kid"] == "https://upb.example/keys/rsa-01"
    assert jwt.decode(con_perfil, llave.public_key(), algorithms=["RS256"])["jti"] == claims["jti"]
    await _revocar(client, emisor, cid)
    await _minar_api(client)
    estado = (await client.get(f"/credentials/verify/{cid}")).json()
    args[1] = str(tmp_path / "revocada.jwt")
    with pytest.raises(SystemExit, match="1"):
        emitir_openbadge.main(args)
    assert not (tmp_path / "revocada.jwt").exists()
