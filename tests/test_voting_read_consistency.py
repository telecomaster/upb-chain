"""Regresiones HTTP de lectura durante la confirmación de una elección."""
import asyncio
import hashlib
import json
from threading import Event
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_candidate
from tests.test_contracts import _votar
from tests.test_credencial_publica_concurrencia import _CandadoObservado
from tests.test_credentials_chain import _minar_api


pytestmark = pytest.mark.integration
RUTA_RECUENTO = "/contracts/voting/ponderada"
RUTA_LISTADO = "/elections"
RUTA_DETALLE = "/elections/ponderada"
RUTAS = (RUTA_RECUENTO, RUTA_LISTADO, RUTA_DETALLE)


@pytest_asyncio.fixture
async def nodo(tmp_path):
    autoridad, votante = Wallet.generate(), Wallet.generate()
    app = make_app(tmp_path, autoridad=autoridad, peers=[])
    cadena = app.state.node.blockchain
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            yield SimpleNamespace(cliente=cliente, cadena=cadena, autoridad=autoridad, votante=votante)
    finally:
        cadena.close()


@pytest_asyncio.fixture
async def ponderada(nodo):
    cliente, autoridad, votante = nodo.cliente, nodo.autoridad, nodo.votante
    moneda = await cliente.post("/tokens/mint", json={"recipient": votante.address, "amount": 20})
    assert moneda.status_code == 200, moneda.text
    assert await _minar_api(cliente) == 1
    alta = await cliente.post("/elections", json={
        "creator_address": autoridad.address, "private_key_hex": autoridad.private_key_hex,
        "election_id": "ponderada", "options": ["A", "B"], "weight_rule": "by_pupb_balance_snapshot",
        "start_height": 3, "end_height": 3, "cap": 10,
    })
    assert alta.status_code == 200, alta.text
    assert await _minar_api(cliente) == 2
    vacia = await cliente.get(RUTA_RECUENTO)
    assert vacia.status_code == 200
    assert vacia.json()["tally"] == {"A": 0, "B": 0}
    assert "snapshot" not in vacia.json()["config"]
    voto = await _votar(cliente, votante, "ponderada", "A")
    assert voto.status_code == 200, voto.text
    return nodo


async def _leer_durante_confirmacion(nodo, ruta, monkeypatch):
    """Confirma un bloque válido cuando el lector llega al estado de la elección."""
    cadena = nodo.cadena
    bloque = mine_candidate(cadena)
    confirmado = Event()

    def esperar_confirmacion():
        assert confirmado.wait(5), "No terminó la confirmación del voto"

    observado = _CandadoObservado(cadena._lock, esperar_confirmacion)
    leer_estado = cadena.contract_state

    def intercalar_lectura_sin_candado(nombre):
        estado = leer_estado(nombre)
        if nombre == "voting" and not observado.ingreso.is_set():
            observado.ingreso.set()
            esperar_confirmacion()
        return estado

    def confirmar_bloque():
        try:
            assert observado.ingreso.wait(5), "La consulta no llegó al estado de votación"
            return cadena.add_block(bloque)
        finally:
            confirmado.set()

    with monkeypatch.context() as parche:
        parche.setattr(cadena, "_lock", observado)
        parche.setattr(cadena, "contract_state", intercalar_lectura_sin_candado)
        escritura = asyncio.get_running_loop().run_in_executor(None, confirmar_bloque)
        try:
            return await nodo.cliente.get(ruta)
        finally:
            assert await asyncio.wait_for(escritura, 6) == (True, "OK")


async def test_recuento_del_primer_voto_no_devuelve_404(nodo, monkeypatch):
    cliente, votante = nodo.cliente, nodo.votante
    ruta = "/contracts/voting/consejo"
    ausente = await cliente.get(ruta)
    assert ausente.status_code == 404 and ausente.json() == {"detail": "Elección sin votos"}

    voto = await _votar(cliente, votante, "consejo", "A")
    assert voto.status_code == 200, voto.text
    otro_voto = await _votar(cliente, Wallet.generate(), "otra-eleccion", "B")
    assert otro_voto.status_code == 200, otro_voto.text
    moneda = await cliente.post("/tokens/mint", json={"recipient": votante.address, "amount": 1})
    assert moneda.status_code == 200, moneda.text
    antes = await cliente.get(ruta)
    durante = await _leer_durante_confirmacion(nodo, ruta, monkeypatch)
    despues = await cliente.get(ruta)

    assert antes.status_code == despues.status_code == 200
    pendiente = {
        "election_id": "consejo", "total_votes": 0, "tally": {}, "weighted": False,
        "config": None, "weights": {}, "voters": [], "pending_votes": 1, "height": 0,
    }
    assert antes.json() == pendiente
    assert despues.json() == {
        **pendiente, "total_votes": 1, "tally": {"A": 1}, "voters": [votante.address],
        "pending_votes": 0, "height": 1,
    }
    assert durante.status_code == 200, durante.text
    assert durante.json() in (antes.json(), despues.json())


@pytest.mark.parametrize("ruta", RUTAS, ids=["recuento", "listado", "detalle"])
async def test_voto_ponderado_y_cierre_se_leen_juntos(ponderada, monkeypatch, ruta):
    cliente, votante = ponderada.cliente, ponderada.votante
    antes = await cliente.get(ruta)
    durante = await _leer_durante_confirmacion(ponderada, ruta, monkeypatch)
    despues = await cliente.get(ruta)
    assert antes.status_code == durante.status_code == despues.status_code == 200
    previa, final = antes.json(), despues.json()
    assert (previa["height"], final["height"]) == (2, 3)

    if ruta == RUTA_RECUENTO:
        assert previa["pending_votes"] == 1 and previa["total_votes"] == 0
        assert final["pending_votes"] == 0 and final["total_votes"] == 1
        assert final["voters"] == [votante.address]
        assert final["weights"] == {votante.address: 10}
        assert final["config"] == previa["config"]
        assert final["config"]["cap"] == 10 and "snapshot" not in final["config"]
    else:
        inicial = previa["elections"][0] if ruta == RUTA_LISTADO else previa
        resultado = final["elections"][0] if ruta == RUTA_LISTADO else final
        assert inicial["status"] == "open" and inicial["total_votes"] == 0
        assert resultado["status"] == "closed" and resultado["total_votes"] == 1
        assert resultado["turnout"] == {"voters": 1, "total_weight": 10}
        assert "snapshot" not in resultado
        if ruta == RUTA_DETALLE:
            assert inicial["tally"] is inicial["certification"] is None
            cert = {
                "election_id": "ponderada", "tally": {"A": 10, "B": 0}, "voters": 1,
                "close_height": 3, "close_block_hash": ponderada.cadena.chain[3].hash,
            }
            digest = hashlib.sha256(
                json.dumps(cert, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            assert resultado["certification"] == {**cert, "digest": digest}

    resultado = final["elections"][0] if ruta == RUTA_LISTADO else final
    assert resultado["tally"] == {"A": 10, "B": 0}
    assert durante.json() in (previa, final), f"Lectura intercalada incoherente: {durante.json()}"


@pytest.mark.parametrize("ruta", RUTAS, ids=["recuento", "listado", "detalle"])
async def test_salud_responde_mientras_la_consulta_de_eleccion_espera(ponderada, monkeypatch, ruta):
    cliente, cadena = ponderada.cliente, ponderada.cadena
    referencia = await cliente.get(ruta)
    bucle = asyncio.get_running_loop()
    candado = cadena._lock
    tomado, intento = asyncio.Event(), asyncio.Event()
    soltar, liberado = Event(), Event()

    def retener():
        with candado:
            bucle.call_soon_threadsafe(tomado.set)
            soltar.wait(3)
            liberado.set()

    observado = _CandadoObservado(candado, lambda: bucle.call_soon_threadsafe(intento.set))
    with monkeypatch.context() as parche:
        parche.setattr(cadena, "_lock", observado)
        retencion = bucle.run_in_executor(None, retener)
        consulta = lector = None
        try:
            await asyncio.wait_for(tomado.wait(), 5)
            consulta = asyncio.create_task(cliente.get(ruta))
            lector = asyncio.create_task(intento.wait())
            listas, _ = await asyncio.wait((consulta, lector), timeout=5,
                                          return_when=asyncio.FIRST_COMPLETED)
            assert lector in listas, "La consulta no intentó adquirir el candado"
            salud = await cliente.get("/health")
            assert salud.status_code == 200 and salud.json()["height"] == 2
            assert not liberado.is_set(), "/health esperó al candado de la cadena"
            assert not consulta.done(), "La consulta respondió con el candado retenido"
        finally:
            soltar.set()
            await retencion
            if lector is not None and not lector.done():
                lector.cancel()
                await asyncio.gather(lector, return_exceptions=True)
            if consulta is not None:
                respuesta = await asyncio.wait_for(consulta, 5)

    assert respuesta.status_code == referencia.status_code == 200
    assert respuesta.content == referencia.content
