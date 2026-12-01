"""El mismo diploma descargado mantiene su firma antes y después de la revocación."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from blockchain.core.transaction import Transaction
from blockchain.core.wallet import Wallet
from scripts.verificar_diploma import main
from tests.test_credentials_chain import (
    _datos, _emitir, _minar_api, _registrar, _revocar, client, nodo,
)


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("desfase", [None, -11], ids=["sin-vencimiento", "vencimiento-con-zona"])
async def test_compartir_diploma(client, nodo, tmp_path, monkeypatch, capsys, desfase):
    emisor, estudiante = Wallet.generate(), Wallet.generate()
    await _registrar(client, emisor)
    datos = _datos()
    if desfase is not None:
        vigencia = datetime.now(timezone.utc) + timedelta(hours=2)
        datos["expiry_date"] = vigencia.astimezone(timezone(timedelta(hours=desfase))).isoformat()
    emision = await _emitir(client, emisor, estudiante, datos)
    assert emision.status_code == 200, emision.text
    cid = emision.json()["credential_id"]
    ruta = f"/credentials/{cid}/diploma"
    assert (await client.get(ruta)).status_code == 404
    await _minar_api(client)
    descarga = await client.get(ruta)
    assert descarga.status_code == 200
    assert "attachment" in descarga.headers["content-disposition"]
    assert all(s not in descarga.text for s in ("grade", "Carla Rojas", "salts", "private_record"))
    publica = await client.get(f"/public/credentials/verify/{cid}")
    assert publica.status_code == 200, publica.text
    assert publica.json() == {
        "status": "CONFIRMED", "valid": True, "pending_revocation": False,
        "tx_id": descarga.json()["tx_id"],
    }
    respuesta = await client.get(f"/verify/{cid}")
    assert respuesta.status_code == 200, respuesta.text
    pagina = respuesta.text
    assert '<h1 class="v">VÁLIDA</h1>' in pagina
    if desfase is not None:
        assert descarga.json()["payload"]["expiry_date"] == datos["expiry_date"]
        assert datos["expiry_date"] in pagina
    resumen, detalles = pagina.split("<details>", 1)
    assert descarga.json()["payload"]["degree"] in resumen
    assert "Detalles académicos" in detalles and descarga.json()["payload"]["program"] in detalles
    assert "Carla Rojas" not in pagina and "<dt>Nota</dt>" not in pagina
    archivo = tmp_path / "diploma.json"
    archivo.write_bytes(descarga.content)
    args = [str(archivo), "--emisor", emisor.address]
    assert main(args) == 3
    salida = json.loads(capsys.readouterr().out)
    assert salida["firma"] == "VERIFICADA" and salida["estado"] == "DESCONOCIDO"
    assert salida["credencial"] == cid and salida["estudiante"] == estudiante.address
    assert main([str(archivo), "--emisor", estudiante.address]) == 1
    capsys.readouterr()

    bucle = asyncio.get_running_loop()

    def consultar(ruta):
        assert ruta == f"/credentials/verify/{cid}"
        r = asyncio.run_coroutine_threadsafe(client.get(ruta), bucle).result(timeout=10)
        return r.json()

    args += ["--nodo", "http://nodo.test"]
    monkeypatch.setattr("scripts.verificar_diploma.fetch_http", lambda url: consultar)
    assert await asyncio.to_thread(main, args) == 0
    assert json.loads(capsys.readouterr().out)["estado"] == "CONFIRMED"
    await _revocar(client, emisor, cid)
    assert await asyncio.to_thread(main, args) == 1
    assert json.loads(capsys.readouterr().out)["estado"] == "REVOCACIÓN PENDIENTE"
    await _minar_api(client)
    assert await asyncio.to_thread(main, args) == 1
    salida = json.loads(capsys.readouterr().out)
    assert salida["firma"] == "VERIFICADA" and salida["estado"] == "REVOKED"

    def desconectado(ruta):
        raise ConnectionRefusedError

    monkeypatch.setattr("scripts.verificar_diploma.fetch_http", lambda url: desconectado)
    assert main(args) == 3
    assert json.loads(capsys.readouterr().out)["estado"] == "DESCONOCIDO"
    alterado = descarga.json()
    alterado["payload"]["degree"] = "Otro título"
    # Incluso recalculando el ID público, no hay firma del emisor sobre el nuevo título.
    alterado["tx_id"] = Transaction.from_dict(alterado)._compute_id()
    archivo.write_text(json.dumps(alterado), encoding="utf-8")
    assert main(args) == 1
    assert "Firma inválida" in capsys.readouterr().out
    duplicado = descarga.text.replace('"degree":', '"degree": "Otro título", "degree":', 1)
    archivo.write_text(duplicado, encoding="utf-8")
    assert main(args) == 1
    assert "claves duplicadas" in capsys.readouterr().out


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize(("dias", "estado", "veredicto"), [
    (None, "EXPIRED", "EXPIRADA"),
    (-1, "EXPIRED", "EXPIRADA"),
    (1, "CONFIRMED", "VÁLIDA"),
], ids=["vencida-con-zona", "fecha-vencida", "fecha-vigente"])
async def test_verificar_vencimiento_diploma(client, tmp_path, monkeypatch, capsys, dias,
                                             estado, veredicto):
    emisor, estudiante = Wallet.generate(), Wallet.generate()
    await _registrar(client, emisor)
    if dias is None:
        vencimiento = datetime.now(timezone.utc) - timedelta(hours=2)
        fecha = vencimiento.astimezone(timezone(timedelta(hours=13))).isoformat()
    else:
        fecha = (date.today() + timedelta(days=dias)).isoformat()
    emision = await _emitir(client, emisor, estudiante, _datos(expiry_date=fecha))
    assert emision.status_code == 200, emision.text
    cid = emision.json()["credential_id"]
    await _minar_api(client)

    ruta_diploma = f"/credentials/{cid}/diploma"
    descarga = await client.get(ruta_diploma)
    assert descarga.status_code == 200, descarga.text
    assert "attachment" in descarga.headers["content-disposition"]
    assert {"student_name", "grade", "salts", "private_record"}.isdisjoint(descarga.json()["payload"])
    assert descarga.json()["payload"]["expiry_date"] == fecha
    archivo = tmp_path / "diploma.json"
    archivo.write_bytes(descarga.content)
    args = [str(archivo), "--emisor", emisor.address]
    assert main(args) == 3
    salida = json.loads(capsys.readouterr().out)
    assert salida["firma"] == "VERIFICADA" and salida["estado"] == "DESCONOCIDO"

    ruta_verificacion = f"/credentials/verify/{cid}"
    verificacion = await client.get(ruta_verificacion)
    assert verificacion.status_code == 200, verificacion.text
    assert verificacion.json()["status"] == estado
    assert verificacion.json()["valid"] is (estado == "CONFIRMED")
    pagina = await client.get(f"/verify/{cid}")
    assert pagina.status_code == 200, pagina.text
    assert f'<h1 class="v">{veredicto}</h1>' in pagina.text

    bucle = asyncio.get_running_loop()

    def consultar(ruta):
        assert ruta == ruta_verificacion
        peticion = asyncio.run_coroutine_threadsafe(client.get(ruta), bucle)
        return peticion.result(timeout=10).json()

    monkeypatch.setattr("scripts.verificar_diploma.fetch_http", lambda url: consultar)
    codigo = await asyncio.to_thread(main, args + ["--nodo", "http://nodo.test"])
    assert codigo == (0 if estado == "CONFIRMED" else 1)
    salida = json.loads(capsys.readouterr().out)
    assert salida["firma"] == "VERIFICADA" and salida["estado"] == estado

    async def estado_billetera():
        respuesta = await client.get(f"/credentials/student/{estudiante.address}")
        assert respuesta.status_code == 200, respuesta.text
        credencial, = respuesta.json()["credentials"]
        assert credencial["credential_id"] == cid
        return credencial["status"]

    assert await estado_billetera() == ("ACTIVE" if estado == "CONFIRMED" else "EXPIRED")

    revocacion = await _revocar(client, emisor, cid)
    assert revocacion.status_code == 200, revocacion.text
    await _minar_api(client)
    assert await estado_billetera() == "REVOKED"
    otra_descarga = await client.get(ruta_diploma)
    assert otra_descarga.status_code == 200 and otra_descarga.content == descarga.content
    assert await asyncio.to_thread(main, args + ["--nodo", "http://nodo.test"]) == 1
    salida = json.loads(capsys.readouterr().out)
    assert salida["firma"] == "VERIFICADA" and salida["estado"] == "REVOKED"
