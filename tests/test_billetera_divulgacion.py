"""La billetera comparte únicamente los campos elegidos de un compromiso real."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from blockchain.core import commitment
from blockchain.core.wallet import Wallet
from tests.test_credentials_chain import _datos, _emitir, _minar_api, _registrar, client, nodo


@pytest.mark.integration
@pytest.mark.asyncio
async def test_divulgacion_local_de_un_registro_emitido(client):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js no disponible")

    emisor, titular = Wallet.generate(), Wallet.generate()
    await _registrar(client, emisor)
    campos = {
        "student_name": "Titular sintético de prueba",
        "grade": 94.25,
        "metadata": {"cohorte": ["grupo ficticio", 3], "privado": True},
    }
    emision = await _emitir(client, emisor, titular, _datos(**campos))
    assert emision.status_code == 200, emision.text
    emitida = emision.json()
    await _minar_api(client)

    billetera = await client.get("/billetera")
    assert billetera.status_code == 200
    assert 'id="divulgacion-archivo"' in billetera.text
    assert 'id="divulgacion-descargar"' in billetera.text
    lista = await client.get(f"/credentials/student/{titular.address}")
    credencial, = lista.json()["credentials"]
    registro = emitida["private_record"]
    assert credencial["credential_id"] == registro["credential_id"]
    assert credencial["fields_root"] == registro["fields_root"]

    js = Path(__file__).parent / "js" / "billetera_divulgacion.mjs"
    resultado = subprocess.run(
        [node, str(js)],
        input=json.dumps({"registro": registro, "credencial": credencial}, ensure_ascii=False),
        encoding="utf-8", capture_output=True, check=False, timeout=20,
    )
    assert resultado.returncode == 0, resultado.stderr
    paquete = json.loads(resultado.stdout)
    assert paquete == commitment.build_disclosure(registro, ["grade"])
    campo_revelado, = paquete["revealed"]
    assert commitment.verify_field(credencial["fields_root"], campo_revelado)
    for nombre in ("student_name", "metadata"):
        assert nombre not in resultado.stdout
        assert registro["salts"][nombre] not in resultado.stdout
        assert json.dumps(campos[nombre], ensure_ascii=False) not in resultado.stdout
    assert "grupo ficticio" not in resultado.stdout
