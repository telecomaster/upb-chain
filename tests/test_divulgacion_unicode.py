"""La billetera y el kiosco reproducen el orden Unicode del emisor."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from blockchain.core import commitment
from blockchain.core.wallet import Wallet
from tests.test_credentials_chain import _datos, _emitir, _minar_api, _registrar, client, nodo


CLAVE_BMP = "grado\uf900"
CLAVE_ASTRAL = "grado\U0001f4d8"
NOMBRE_OMITIDO = "Nombre sintético reservado"


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize(("privados", "seleccionados"), [
    pytest.param(
        {"metadata": {"grado": [{CLAVE_ASTRAL: "A", CLAVE_BMP: 1.0}]}},
        ["metadata"], id="objeto-anidado",
    ),
    pytest.param(
        {CLAVE_ASTRAL: "A", CLAVE_BMP: "B"},
        [CLAVE_ASTRAL, CLAVE_BMP], id="nombres-de-campos",
    ),
])
async def test_divulgacion_respeta_el_orden_unicode_del_emisor(client, privados, seleccionados):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js no disponible")

    emisor, titular = Wallet.generate(), Wallet.generate()
    await _registrar(client, emisor)
    datos = _datos(student_name=NOMBRE_OMITIDO, **privados)
    emision = await _emitir(client, emisor, titular, datos)
    assert emision.status_code == 200, emision.text
    registro = emision.json()["private_record"]
    await _minar_api(client)

    lista = await client.get(f"/credentials/student/{titular.address}")
    credencial, = lista.json()["credentials"]
    assert credencial["fields_root"] == registro["fields_root"]
    assert NOMBRE_OMITIDO not in lista.text
    paquete_emisor = commitment.build_disclosure(registro, sorted(seleccionados))

    js = Path(__file__).parent / "js" / "divulgacion_unicode.mjs"
    resultado = subprocess.run(
        [node, str(js)],
        input=json.dumps({
            "registro": registro, "credencial": credencial, "seleccionados": seleccionados,
            "paqueteEmisor": paquete_emisor,
        }, ensure_ascii=False),
        encoding="utf-8", capture_output=True, check=False, timeout=20,
    )
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout == commitment.canonical_value(paquete_emisor).decode("utf-8")
    for campo in json.loads(resultado.stdout)["revealed"]:
        assert commitment.verify_field(credencial["fields_root"], campo)
    for nombre in ("student_name", "grade"):
        assert nombre not in resultado.stdout
        assert registro["salts"][nombre] not in resultado.stdout
    assert NOMBRE_OMITIDO not in resultado.stdout
