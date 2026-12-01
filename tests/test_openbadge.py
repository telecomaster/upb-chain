"""Emisión de un diploma sintético con el flujo público del nodo y firma Open Badges."""
import base64
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from xml.etree import ElementTree as ET

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt
import pytest

from blockchain.core.wallet import Wallet
from scripts import emitir_openbadge, estado_openbadge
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


@pytest.mark.integration
async def test_revocacion_ob3_w3c(client, nodo, tmp_path, monkeypatch):
    emisor, estudiante = Wallet.generate(), Wallet.generate()
    await _registrar(client, emisor)
    respuesta = await _emitir(client, emisor, estudiante, _datos(expiry_date="2099-04-01"))
    cid = respuesta.json()["credential_id"]
    await _minar_api(client)
    diploma = tmp_path / "diploma.json"
    diploma.write_text((await client.get(f"/credentials/{cid}/diploma")).text, encoding="utf-8")
    estado_emision = (await client.get(f"/credentials/verify/{cid}")).json()
    ruta_resumen = f"/credentials/issuer/{emisor.address}"
    historial = (await client.get(ruta_resumen)).json()
    llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = tmp_path / "emisor.pem"
    pem.write_bytes(llave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    jwk = tmp_path / "emisor.jwk"
    jwk.write_text(jwt.algorithms.RSAAlgorithm.to_jwk(llave.public_key()), encoding="utf-8")
    registro, lista, jwt_diploma = (tmp_path / nombre for nombre in ("indices.sqlite", "estado.jwt", "diploma.jwt"))
    perfil, kid = "https://upb.example/perfil", "https://upb.example/llave"
    url_lista = "https://upb.example/estado"
    comunes = ["--emisor", emisor.address, "--perfil", perfil, "--kid", kid, "--llave", str(pem)]
    args_estado = [str(registro), *comunes]
    assert estado_openbadge.main([*args_estado, "iniciar", url_lista]) == 0

    def consultar(ruta):
        if ruta == f"/credentials/verify/{cid}":
            return estado_emision
        assert ruta == ruta_resumen
        return historial

    for herramienta in (emitir_openbadge, estado_openbadge):
        monkeypatch.setattr(herramienta, "fetch_http", lambda _: consultar)
    args_emision = [str(diploma), str(jwt_diploma), *comunes, "--nodo", "http://127.0.0.1",
                    "--registro-estado", str(registro)]
    args_actualizar = [*args_estado, "actualizar", str(lista), "--nodo", "http://127.0.0.1"]
    assert emitir_openbadge.main(args_emision) == 0
    token_original = jwt_diploma.read_text(encoding="utf-8")
    ruta_svg = f"/credentials/{cid}/openbadge.svg"
    estudiante_url = f"/credentials/student/{estudiante.address}"
    assert not (await client.get(estudiante_url)).json()["credentials"][0]["openbadge_available"]
    assert (await client.get(ruta_svg)).status_code == 404
    carpeta = Path(nodo.node.settings.data_dir) / "openbadges"
    carpeta.mkdir()
    args_svg = [args_emision[0], str(carpeta), *args_emision[2:]]
    assert emitir_openbadge.main(args_svg) == emitir_openbadge.main(args_svg) == 0
    assert (await client.get(estudiante_url)).json()["credentials"][0]["openbadge_available"]
    descarga = await client.get(ruta_svg)
    assert descarga.status_code == 200 and descarga.headers["content-type"] == "image/svg+xml"
    assert f'diploma-{cid}.svg' in descarga.headers["content-disposition"]
    raiz = ET.fromstring(descarga.content)
    incrustado = raiz.find("{https://purl.imsglobal.org/ob/v3p0}credential")
    assert incrustado is not None and incrustado.get("verify") == token_original
    diploma_svg = tmp_path / "openbadge-descargado.svg"
    diploma_svg.write_bytes(descarga.content)
    assert "Carla Rojas" not in descarga.text and "grade" not in descarga.text
    assert jwt.get_unverified_header(token_original)["typ"] == "JWT"
    claims = jwt.decode(token_original, llave.public_key(), algorithms=["RS256"])
    entrada = claims["credentialStatus"]
    assert entrada["statusListCredential"] == url_lista
    assert emitir_openbadge.main([args_emision[0], str(tmp_path / "reemitido.jwt"), *args_emision[2:]]) == 0
    assert (tmp_path / "reemitido.jwt").read_text(encoding="utf-8") == token_original
    node = shutil.which("node")
    script = Path(__file__).resolve().parents[1] / "scripts" / "verificar_estado_openbadge.mjs"
    script_svg = script.with_name("verificar_estado_openbadge_svg.py")

    def verificar(codigo, texto, archivo=jwt_diploma):
        if node:
            comando = [sys.executable, str(script_svg)] if archivo.suffix == ".svg" else [
                node, str(script)]
            resultado = subprocess.run([*comando, str(archivo), str(lista), str(jwk), perfil, kid],
                                       capture_output=True, text=True,
                                       env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                                       encoding="utf-8", timeout=10)
            assert resultado.returncode == codigo, resultado.stdout + resultado.stderr
            assert texto in resultado.stdout + resultado.stderr
            if codigo == 2:
                assert not resultado.stdout.strip()
                assert "ESTADO SIN VERIFICAR" in resultado.stderr

    def lista_firmada(revocada):
        assert estado_openbadge.main(args_actualizar) == 0
        token_lista = lista.read_text(encoding="utf-8")
        assert jwt.get_unverified_header(token_lista)["typ"] == "vc+jwt"
        datos = jwt.decode(token_lista, llave.public_key(), algorithms=["RS256"])
        assert datos["id"] == url_lista and datos["issuer"] == perfil
        assert cid not in json.dumps(datos) and estudiante.address not in json.dumps(datos)
        codificado = datos["credentialSubject"]["encodedList"]
        bits = gzip.decompress(base64.urlsafe_b64decode(codificado[1:] + "==="))
        assert len(bits) == 16384
        assert int.from_bytes(bits).bit_count() == int(revocada)
        modulo = os.environ.get("UPB_OB3_BITSTRING_MODULE")
        if modulo:
            evaluacion = """
            import assert from "node:assert/strict";
            const [modulo, vc, lista, revocada] = process.argv.slice(1);
            const {checkStatus} = await import(modulo);
            const credencial = JSON.parse(vc);
            const estado = JSON.parse(lista);
            const resultado = await checkStatus({
                credential: credencial,
                documentLoader: async url => {
                    assert.equal(url, estado.id);
                    return {document: estado};
                },
                verifyBitstringStatusListCredential: false
            });
            assert.equal(resultado.verified, true, resultado.error?.message);
            assert.equal(resultado.results[0].status, revocada === "True");
            console.log(revocada === "True" ? "revocada" : "vigente");
            """
            resultado = subprocess.run([node, "--input-type=module", "-e", evaluacion,
                                        Path(modulo).resolve().as_uri(), json.dumps(claims),
                                        json.dumps(datos), str(revocada)], capture_output=True, text=True,
                                       encoding="utf-8", timeout=10)
            assert resultado.returncode == 0, resultado.stderr
            assert resultado.stdout.strip() == ("revocada" if revocada else "vigente")
        return datos

    lista_firmada(False)
    verificar(0, "VIGENTE")
    verificar(0, "VIGENTE", diploma_svg)
    modificado = tmp_path / "openbadge-modificado.svg"
    sin_credencial = ET.fromstring(descarga.content)
    sin_credencial.remove(sin_credencial.find(incrustado.tag))
    modificado.write_bytes(ET.tostring(sin_credencial, encoding="utf-8"))
    verificar(2, "ESTADO SIN VERIFICAR", modificado)
    ambiguo = ET.fromstring(descarga.content)
    ET.SubElement(ambiguo, incrustado.tag, verify=token_original)
    modificado.write_bytes(ET.tostring(ambiguo, encoding="utf-8"))
    verificar(2, "ESTADO SIN VERIFICAR", modificado)
    alterado = ET.fromstring(descarga.content)
    cabecera, carga, firma = token_original.split(".")
    otro_inicio = "A" if firma[0] != "A" else "B"
    alterado.find(incrustado.tag).set("verify", f"{cabecera}.{carga}.{otro_inicio}{firma[1:]}")
    modificado.write_bytes(ET.tostring(alterado, encoding="utf-8"))
    verificar(2, "Firma RSA inv", modificado)
    estado_previo = lista.read_bytes()
    monkeypatch.setattr(estado_openbadge, "fetch_http",
                        lambda _: lambda ruta: {"issuer_address": emisor.address, "credentials": []})
    with pytest.raises(SystemExit, match="1"):
        estado_openbadge.main(args_actualizar)
    assert lista.read_bytes() == estado_previo
    monkeypatch.setattr(estado_openbadge, "fetch_http", lambda _: consultar)
    await _revocar(client, emisor, cid)
    historial = (await client.get(ruta_resumen)).json()
    lista_firmada(False)
    verificar(0, "VIGENTE")
    await _minar_api(client)
    historial = (await client.get(ruta_resumen)).json()
    lista_firmada(True)
    verificar(1, "REVOCADA")
    verificar(1, "REVOCADA", diploma_svg)
    assert (await client.get(estudiante_url)).json()["credentials"][0]["openbadge_available"]
    assert (await client.get(ruta_svg)).content == descarga.content
    assert jwt_diploma.read_text(encoding="utf-8") == token_original
    historial["credentials"][0]["status"] = "CONFIRMED"
    datos = lista_firmada(True)
    verificar(1, "REVOCADA")
    datos["exp"] = 1
    datos["validUntil"] = "1970-01-01T00:00:01Z"
    expirada = jwt.encode(datos, llave, algorithm="RS256", headers={"kid": kid, "typ": "vc+jwt"})
    lista.write_text(expirada, encoding="utf-8")
    verificar(2, "Fuera del intervalo")
    cabecera, _, firma = expirada.split(".")
    _, carga, _ = token_original.split(".")
    lista.write_text(f"{cabecera}.{carga}.{firma}", encoding="utf-8")
    verificar(2, "Firma RSA inv")
