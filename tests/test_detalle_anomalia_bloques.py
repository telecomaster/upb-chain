"""Las consultas históricas calculan la anomalía con los predecesores del bloque."""
import time

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.transaction import create_vote_transaction
from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_candidate, reiniciar_nodo


def _confirmar_voto(cadena, firmante, altura, sello, monkeypatch):
    voto = create_vote_transaction(
        firmante.address, f"rama-{cadena.node_id}-{altura}", "A", firmante.private_key_hex,
        nonce=altura,
    )
    with monkeypatch.context() as reloj:
        reloj.setattr(cadena, "_next_block_timestamp", lambda: sello)
        bloque = mine_candidate(cadena, [voto])
    ok, motivo = cadena.add_block(bloque)
    assert ok, motivo
    return bloque


@pytest.mark.asyncio
@pytest.mark.parametrize("reiniciar_antes_del_atipico", [False, True],
                         ids=["misma-sesion", "reinicio-antes-del-atipico"])
async def test_detalle_de_bloques_preserva_intervalo_y_alerta_en_el_tiempo(
    tmp_path, monkeypatch, reiniciar_antes_del_atipico,
):
    app = make_app(tmp_path, consensus="pow", peers=[], admin_api_key="")
    nodo = app.state.node
    firmante = Wallet.generate()
    inicio = int(time.time()) - 350

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            async def minar(altura, sello):
                voto = create_vote_transaction(
                    firmante.address, f"intervalos-{altura}", "A", firmante.private_key_hex,
                    nonce=altura,
                )
                aceptada = await cliente.post("/transactions", json=voto.to_dict())
                assert aceptada.status_code == 200, aceptada.text
                with monkeypatch.context() as reloj:
                    reloj.setattr(nodo.blockchain, "_next_block_timestamp", lambda: sello)
                    bloque = await cliente.post("/blocks/mine", json={})
                assert bloque.status_code == 200, bloque.text
                assert bloque.json()["block"]["header"]["index"] == altura

            async def detalle(altura):
                r = await cliente.get(f"/blocks/{altura}")
                assert r.status_code == 200, r.text
                informe = r.json()["anomaly"]
                assert isinstance(informe.pop("timestamp"), (int, float))
                return informe

            async def alertas_bloques():
                r = await cliente.get("/security/alerts")
                assert r.status_code == 200, r.text
                return [alerta for alerta in r.json()["alerts"] if alerta["event_type"] == "BLOCK_ANOMALY"]

            for altura in range(1, 6):
                await minar(altura, inicio + altura * 10)
            historico_original = await detalle(5)
            for altura in range(6, 13):
                await minar(altura, inicio + altura * 10)
            historico_tras_avance, punta_normal = await detalle(5), await detalle(12)
            alertas_antes = await alertas_bloques()

            if reiniciar_antes_del_atipico:
                nodo.blockchain.close()
                nodo = reiniciar_nodo(app)
                assert await alertas_bloques() == []

            await minar(13, inicio + 290)
            punta_anomala = await detalle(13)
            alertas_despues = await alertas_bloques()
            await minar(14, inicio + 300)
            anomalo_historico = await detalle(13)
            nodo.blockchain.close()
            nodo = reiniciar_nodo(app)
            tras_reinicio = await detalle(13)
            alertas_tras_reinicio = await alertas_bloques()
    finally:
        nodo.blockchain.close()

    assert not alertas_antes
    assert historico_original["score"] == 0.0
    assert punta_normal["score"] == 0.0
    assert historico_tras_avance == historico_original
    assert len(alertas_despues) == 1
    alerta = alertas_despues[0]
    assert punta_anomala["entity_id"] in alerta["message"]
    assert punta_anomala["is_anomaly"] and punta_anomala["score"] == 0.5
    for clave in ("score", "features", "explicacion", "resumen"):
        assert punta_anomala[clave] == alerta["metadata"][clave]
    assert anomalo_historico == tras_reinicio == punta_anomala
    assert alertas_tras_reinicio == []


@pytest.mark.asyncio
async def test_detalle_usa_predecesores_canonicos_tras_reorganizacion(tmp_path, monkeypatch):
    app = make_app(tmp_path, "original", consensus="pow", peers=[])
    app_nueva = make_app(tmp_path, "nueva", consensus="pow", peers=[])
    original = app.state.node.blockchain
    nueva = app_nueva.state.node.blockchain
    firmante = Wallet.generate()
    inicio = int(time.time()) - 250

    try:
        for altura in range(1, 5):
            bloque = _confirmar_voto(original, firmante, altura, inicio + altura * 10, monkeypatch)
            app.state.node.announce_block(bloque.to_dict())
        ok, motivo = nueva.replace_chain([bloque.to_dict() for bloque in original.chain[:3]])
        assert ok, motivo
        reemplazo = _confirmar_voto(nueva, firmante, 3, inicio + 110, monkeypatch)
        _confirmar_voto(nueva, firmante, 4, inicio + 120, monkeypatch)
        _confirmar_voto(nueva, firmante, 5, inicio + 130, monkeypatch)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            anterior = await cliente.get("/blocks/3")
            ok, motivo = original.replace_chain([bloque.to_dict() for bloque in nueva.chain])
            assert ok, motivo
            actual = await cliente.get("/blocks/3")
            assert (await cliente.get("/blocks/6")).status_code == 404
    finally:
        original.close()
        nueva.close()

    assert anterior.status_code == actual.status_code == 200
    assert anterior.json()["hash"] != actual.json()["hash"] == reemplazo.hash
    regla = next(regla for regla in actual.json()["anomaly"]["explicacion"]
                 if regla["caracteristica"] == "desvio_intervalo")
    assert (regla["valor"], regla["referencia"], regla["contribucion"]) == (40, 120, 0)


@pytest.mark.asyncio
async def test_alerta_de_bloque_adoptado_usa_prefijo_canonico(tmp_path, monkeypatch):
    app = make_app(tmp_path, "original", consensus="pow", peers=[])
    app_nueva = make_app(tmp_path, "nueva", consensus="pow", peers=[])
    nodo = app.state.node
    original = nodo.blockchain
    nueva = app_nueva.state.node.blockchain
    firmante = Wallet.generate()
    inicio = int(time.time()) - 350

    try:
        for altura in range(1, 14):
            bloque = _confirmar_voto(original, firmante, altura, inicio + altura * 10, monkeypatch)
            nodo.announce_block(bloque.to_dict())
        ok, motivo = nueva.replace_chain([bloque.to_dict() for bloque in original.chain[:13]])
        assert ok, motivo
        reemplazo = _confirmar_voto(nueva, firmante, 13, inicio + 290, monkeypatch)
        _confirmar_voto(nueva, firmante, 14, inicio + 300, monkeypatch)
        ok, motivo = original.replace_chain([bloque.to_dict() for bloque in nueva.chain])
        assert ok, motivo

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            detalle = await cliente.get("/blocks/13")
            alertas = await cliente.get("/security/alerts")
    finally:
        original.close()
        nueva.close()

    assert detalle.status_code == alertas.status_code == 200
    datos = detalle.json()
    assert datos["hash"] == reemplazo.hash and datos["anomaly"]["is_anomaly"]
    alertas_bloques = [alerta for alerta in alertas.json()["alerts"]
                      if alerta["event_type"] == "BLOCK_ANOMALY"]
    assert len(alertas_bloques) == 1
    alerta = alertas_bloques[0]
    assert datos["anomaly"]["entity_id"] in alerta["message"]
    for clave in ("score", "features", "explicacion", "resumen"):
        assert datos["anomaly"][clave] == alerta["metadata"][clave]
