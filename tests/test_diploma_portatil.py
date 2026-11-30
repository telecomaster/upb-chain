"""El mismo diploma descargado mantiene su firma antes y después de la revocación."""
import asyncio
import json

import pytest

from blockchain.core.transaction import Transaction
from blockchain.core.wallet import Wallet
from scripts.verificar_diploma import main
from tests.test_credentials_chain import (
    _datos, _emitir, _minar_api, _registrar, _revocar, client, nodo,
)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_compartir_diploma(client, nodo, tmp_path, monkeypatch, capsys):
    emisor, estudiante = Wallet.generate(), Wallet.generate()
    await _registrar(client, emisor)
    emision = await _emitir(client, emisor, estudiante, _datos())
    cid = emision.json()["credential_id"]
    ruta = f"/credentials/{cid}/diploma"
    assert (await client.get(ruta)).status_code == 404
    await _minar_api(client)
    descarga = await client.get(ruta)
    assert descarga.status_code == 200
    assert "attachment" in descarga.headers["content-disposition"]
    assert all(s not in descarga.text for s in ("grade", "Carla Rojas", "salts", "private_record"))
    pagina = (await client.get(f"/verify/{cid}")).text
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
