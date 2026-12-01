"""Tests de P1-4: listado por emisor, historial de credencial y formulario del dashboard."""
import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.wallet import Wallet
from tests.helpers import make_app
from tests.test_credentials_chain import (  # noqa: F401  (fixtures y ayudantes)
    _datos, _emitir, _minar_api, _registrar, _revocar, client, nodo,
)

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_emisor_e_historial_emitir_minar_revocar_minar(client):
    emisor, alumno = Wallet.generate(), Wallet.generate()
    await _registrar(client, emisor)
    await _minar_api(client)
    cid = (await _emitir(client, emisor, alumno, _datos(grade=97))).json()["credential_id"]

    r = (await client.get(f"/credentials/issuer/{emisor.address}")).json()
    assert r["count"] == 1 and r["credentials"][0]["status"] == "PENDING"
    h = (await client.get(f"/credentials/{cid}/history")).json()
    assert [e["event"] for e in h["events"]] == ["ISSUE_PENDING"]

    b_emision = await _minar_api(client)
    h = (await client.get(f"/credentials/{cid}/history")).json()
    assert h["status"] == "CONFIRMED" and h["block_index"] == b_emision
    assert h["events"][0] == {"event": "ISSUED", "block": b_emision, "tx_id": h["tx_id"]}

    await _revocar(client, emisor, cid, "Motivo X")
    h = (await client.get(f"/credentials/{cid}/history")).json()
    assert h["events"][-1]["event"] == "REVOKE_PENDING"
    b_rev = await _minar_api(client)

    h = (await client.get(f"/credentials/{cid}/history")).json()
    assert h["status"] == "REVOKED" and h["revocation_block"] == b_rev
    assert [e["event"] for e in h["events"]] == ["ISSUED", "REVOKED"]
    assert h["events"][1]["reason"] == "Motivo X"
    lista = (await client.get(f"/credentials/issuer/{emisor.address}")).json()["credentials"]
    assert lista[0]["verdict"] == "REVOCADA"
    # No se exponen notas ni nombre
    for d in (lista[0], h):
        assert "grade" not in d and "student_name" not in d and "metadata" not in d
        assert "Carla" not in str(d)


@pytest.mark.asyncio
async def test_verificador_e_historial_de_revocacion_de_un_diploma_vencido(client, nodo):
    emisor, estudiante = Wallet.generate(), Wallet.generate()
    await _registrar(client, emisor)
    datos = _datos(issue_date="2000-01-01", expiry_date="2001-01-01")
    emision = await _emitir(client, emisor, estudiante, datos)
    assert emision.status_code == 200
    cid = emision.json()["credential_id"]
    await _minar_api(client)
    publica = f"/public/credentials/verify/{cid}"
    ficha = f"/verify/{cid}"
    historial = f"/credentials/{cid}/history"

    async def comprobar(estado, rotulo, eventos, pendiente=False):
        proyeccion = (await client.get(publica)).json()
        pagina = (await client.get(ficha)).text
        historia = (await client.get(historial)).json()
        assert proyeccion["status"] == estado and proyeccion["valid"] is False
        assert rotulo in pagina
        assert (proyeccion["pending_revocation"], "Revocación pendiente" in pagina,
                [e["event"] for e in historia["events"]]) == (pendiente, pendiente, eventos)
        return historia

    await comprobar("EXPIRED", "EXPIRADA", ["ISSUED"])
    assert (await _revocar(client, emisor, cid)).status_code == 200
    for reabrir in (False, True):
        if reabrir:
            nodo.fastapi.state.node.blockchain.close()
            nodo.reiniciar()
        await comprobar("EXPIRED", "EXPIRADA", ["ISSUED", "REVOKE_PENDING"], pendiente=True)

    altura = await _minar_api(client)
    nodo.fastapi.state.node.blockchain.close()
    nodo.reiniciar()
    historia = await comprobar("REVOKED", "REVOCADA", ["ISSUED", "REVOKED"])
    assert historia["revocation_block"] == altura


@pytest.mark.asyncio
@pytest.mark.parametrize(("modo", "reproducidos"), [("fast", 1), ("full", 3)])
async def test_primera_lectura_del_historial_tras_revocacion(tmp_path, modo, reproducidos):
    autoridad, emisor = Wallet.generate(), Wallet.generate()
    app = make_app(tmp_path, autoridad=autoridad, snapshot_interval=2, revalidate_on_start=modo)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            await _registrar(cliente, emisor)
            await _minar_api(cliente)
            emision = await _emitir(cliente, emisor, Wallet.generate())
            assert emision.status_code == 200
            cid = emision.json()["credential_id"]
            assert await _minar_api(cliente) == 2
            revocacion = await _revocar(cliente, emisor, cid)
            assert revocacion.status_code == 200
            assert await _minar_api(cliente) == 3
            ruta = f"/credentials/{cid}/history"
            respuesta = await cliente.get(ruta)
            assert respuesta.status_code == 200
            esperado = respuesta.json()
            assert esperado["status"] == "REVOKED"
            assert [(e["event"], e["block"], e["tx_id"]) for e in esperado["events"]] == [
                ("ISSUED", 2, emision.json()["tx_id"]), ("REVOKED", 3, revocacion.json()["tx_id"]),
            ]
    finally:
        app.state.node.blockchain.close()

    nueva = make_app(tmp_path, autoridad=autoridad, snapshot_interval=2, revalidate_on_start=modo)
    try:
        async with AsyncClient(transport=ASGITransport(app=nueva), base_url="http://127.0.0.1") as cliente:
            primera = await cliente.get(ruta)
            assert primera.status_code == 200
            assert primera.json() == esperado
        assert nueva.state.node.blockchain.replayed_on_start == reproducidos
    finally:
        nueva.state.node.blockchain.close()


@pytest.mark.asyncio
async def test_historial_desconocido_y_emisor_vacio(client):
    assert (await client.get("/credentials/" + "0" * 32 + "/history")).status_code == 404
    r = (await client.get("/credentials/issuer/nadie")).json()
    assert r["count"] == 0


@pytest.mark.asyncio
async def test_dashboard_contiene_formularios(client):
    t = (await client.get("/laboratorio/panel")).text
    for ident in ("revoke-id", "revoke-reason", "revoke-btn", "history-addr", "history-list"):
        assert f'id="{ident}"' in t
