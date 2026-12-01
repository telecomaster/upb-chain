"""La divulgación de un registro del emisor conserva sus números JSON."""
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
async def test_divulgacion_conserva_un_real_integral_del_registro_original(client):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js no disponible")

    emisor, titular = Wallet.generate(), Wallet.generate()
    await _registrar(client, emisor)
    campos = {
        "student_name": "Titular sintético omitido",
        "grade": 1.0,
        "metadata": {"entero": 2, "decimal": 4.25, "real_integral": 3.0},
    }
    emision = await _emitir(client, emisor, titular, _datos(**campos))
    assert emision.status_code == 200, emision.text
    registro = emision.json()["private_record"]
    assert type(registro["fields"]["grade"]) is float
    assert commitment.record_root(registro) == registro["fields_root"]
    await _minar_api(client)
    lista = await client.get(f"/credentials/student/{titular.address}")
    credencial, = lista.json()["credentials"]
    assert credencial["fields_root"] == registro["fields_root"]

    js = Path(__file__).parent / "js" / "divulgacion_numeros.mjs"
    resultado = subprocess.run(
        [node, str(js)],
        input=json.dumps({"registro": registro, "credencial": credencial}, ensure_ascii=False),
        encoding="utf-8", capture_output=True, check=False, timeout=20,
    )
    assert resultado.returncode == 0, resultado.stderr
    paquete = json.loads(resultado.stdout)
    assert paquete == commitment.build_disclosure(registro, ["grade"])
    campo, = paquete["revealed"]
    assert type(campo["value"]) is float
    assert commitment.verify_field(credencial["fields_root"], campo)
    for nombre in ("student_name", "metadata"):
        assert nombre not in resultado.stdout
        assert registro["salts"][nombre] not in resultado.stdout
    assert campos["student_name"] not in resultado.stdout
    assert "real_integral" not in resultado.stdout
