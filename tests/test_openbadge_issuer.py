"""Publicación optativa de identidad y llaves públicas de Open Badges."""
import json

from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
import jwt
import pytest

from config import ConfigError
from tests.helpers import make_app, make_settings


@pytest.fixture(scope="module")
def llave():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


async def test_perfil_y_llave_publica_verifican_token(tmp_path, llave, monkeypatch):
    origen = "https://credenciales.upb.example"
    perfil = origen + "/emisores/upb"
    kid = origen + "/claves/rsa-01.jwk"
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(llave.public_key(), as_dict=True)
    monkeypatch.setenv("OPENBADGE_ISSUER_BASE_URL", origen + "/")
    monkeypatch.setenv("OPENBADGE_ISSUER_NAME", "Universidad de prueba")
    monkeypatch.setenv("OPENBADGE_PUBLIC_JWKS", json.dumps({"rsa-01": jwk, "rsa-00": jwk}))

    app = make_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://otro.example") as cliente:
        documento = await cliente.get("/emisores/upb")
        assert documento.headers["content-type"] == "application/ld+json"
        assert documento.json()["id"] == perfil
        assert documento.json()["type"] == ["Profile"]
        assert documento.json()["name"] == "Universidad de prueba"
        assert documento.json()["verificationMethod"] == [origen + "/claves/rsa-00.jwk", kid]

        token = jwt.encode({"iss": perfil}, llave, algorithm="RS256", headers={"kid": kid})
        respuesta = await cliente.get(jwt.get_unverified_header(token)["kid"])
        assert respuesta.headers["content-type"] == "application/jwk+json"
        publicada = respuesta.json()
        assert publicada == {"kty": "RSA", "n": jwk["n"], "e": jwk["e"], "alg": "RS256",
                             "use": "sig", "kid": kid, "iss": perfil}
        assert jwt.decode(token, jwt.PyJWK(publicada).key, algorithms=["RS256"], issuer=perfil)
        conjunto = await cliente.get("/.well-known/jwks.json")
        assert conjunto.headers["content-type"] == "application/jwk-set+json"
        assert conjunto.json()["keys"][1] == publicada
        assert (await cliente.get("/claves/desconocida.jwk")).status_code == 404


async def test_perfil_desactivado_por_omision(tmp_path):
    app = make_app(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://otro.example") as cliente:
        for ruta in ("/emisores/upb", "/claves/rsa-01.jwk", "/.well-known/jwks.json"):
            assert (await cliente.get(ruta)).status_code == 404


def test_rechaza_jwk_privada_sin_mostrar_sus_parametros(tmp_path, llave):
    privada = jwt.algorithms.RSAAlgorithm.to_jwk(llave, as_dict=True)
    with pytest.raises(ConfigError, match="JWK pública RSA") as error:
        make_settings(tmp_path, openbadge_issuer_base_url="https://credenciales.upb.example",
                      openbadge_issuer_name="Universidad de prueba",
                      openbadge_public_jwks={"rsa-01": privada})
    assert privada["d"] not in str(error.value)


@pytest.mark.parametrize("origen", ["http://example.test", "https://example.test/ruta",
                                  "https://usuario@example.test", "https://example.test?"])
def test_rechaza_origenes_no_https_o_con_componentes_extra(tmp_path, origen):
    with pytest.raises(ConfigError, match="origen HTTPS"):
        make_settings(tmp_path, openbadge_issuer_base_url=origen)


def test_rechaza_perfil_parcial(tmp_path):
    with pytest.raises(ConfigError, match="el perfil Open Badges requiere"):
        make_settings(tmp_path, openbadge_issuer_base_url="https://credenciales.upb.example")
