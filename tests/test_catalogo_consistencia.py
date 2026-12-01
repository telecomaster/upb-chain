"""Lectura del catálogo mientras se confirma un canje."""
import asyncio
from threading import Event

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from blockchain.contracts.tokens import receipt_id_of
from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_candidate
from tests.test_credencial_publica_concurrencia import _CandadoObservado
from tests.test_credentials_chain import _minar_api


pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def canje_pendiente(tmp_path):
    autoridad, comprador, caja = (Wallet.generate() for _ in range(3))
    app = make_app(tmp_path, autoridad=autoridad, peers=[])
    cadena = app.state.node.blockchain
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
            alta = await cliente.post("/tokens/redeem-addresses", json={
                "redeem_address": caja.address, "label": "Imprenta",
            })
            assert alta.status_code == 200, alta.text
            assert await _minar_api(cliente) == 1
            item = await cliente.post("/catalog", json={
                "item_id": "impresiones", "title": "50 impresiones", "price": 5, "stock": 1,
                "redeem_address": caja.address,
            })
            assert item.status_code == 200, item.text
            moneda = await cliente.post("/tokens/mint", json={"recipient": comprador.address, "amount": 20})
            assert moneda.status_code == 200, moneda.text
            assert await _minar_api(cliente) == 2
            canje = await cliente.post("/tokens/redeem", json={
                "sender": comprador.address, "private_key_hex": comprador.private_key_hex,
                "redeem_address": caja.address, "amount": 5, "item_id": "impresiones",
            })
            assert canje.status_code == 200, canje.text
            yield cliente, cadena, comprador.address, caja.address, canje.json()["tx_id"]
    finally:
        cadena.close()


async def test_catalogo_lee_stock_y_altura_del_mismo_bloque(canje_pendiente, monkeypatch):
    cliente, cadena, comprador, caja, tx_id = canje_pendiente
    antes = await cliente.get("/catalog")
    recibos = f"/catalog/receipts/{comprador}"
    assert (await cliente.get(recibos)).json() == {"address": comprador, "receipts": []}
    bloque = mine_candidate(cadena)
    confirmado = Event()

    def esperar_confirmacion():
        assert confirmado.wait(5), "No terminó la confirmación del canje"

    observado = _CandadoObservado(cadena._lock, esperar_confirmacion)
    leer_estado = cadena.contract_state

    def intercalar_lectura_sin_candado(nombre):
        estado = leer_estado(nombre)
        if nombre == "tokens" and not observado.ingreso.is_set():
            observado.ingreso.set()
            esperar_confirmacion()
        return estado

    def confirmar_bloque():
        try:
            assert observado.ingreso.wait(5), "El catálogo no llegó al estado de tokens"
            return cadena.add_block(bloque)
        finally:
            confirmado.set()

    with monkeypatch.context() as parche:
        parche.setattr(cadena, "_lock", observado)
        parche.setattr(cadena, "contract_state", intercalar_lectura_sin_candado)
        escritura = asyncio.get_running_loop().run_in_executor(None, confirmar_bloque)
        try:
            durante = await cliente.get("/catalog")
        finally:
            assert await asyncio.wait_for(escritura, 6) == (True, "OK")

    despues, recibo = await cliente.get("/catalog"), await cliente.get(recibos)
    assert antes.status_code == durante.status_code == despues.status_code == recibo.status_code == 200
    item = {
        "item_id": "impresiones", "title": "50 impresiones", "price": 5, "stock": 1,
        "redeem_address": caja,
    }
    previa = {"height": 2, "symbol": "PUPB", "items": [item]}
    posterior = {"height": 3, "symbol": "PUPB", "items": [{**item, "stock": 0}]}
    assert antes.json() == previa
    assert despues.json() == posterior
    assert recibo.json() == {"address": comprador, "receipts": [{
        "receipt_id": receipt_id_of(tx_id), "buyer": comprador, "item_id": "impresiones",
        "price": 5, "redeem_address": caja, "block_index": 3, "tx_id": tx_id,
    }]}
    assert durante.json() in (previa, posterior), f"Altura y stock incoherentes: {durante.json()}"


async def test_catalogo_deja_responder_salud_con_la_cadena_ocupada(canje_pendiente, monkeypatch):
    cliente, cadena, *_ = canje_pendiente
    referencia = await cliente.get("/catalog")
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
            consulta = asyncio.create_task(cliente.get("/catalog"))
            lector = asyncio.create_task(intento.wait())
            listas, _ = await asyncio.wait((consulta, lector), timeout=5,
                                          return_when=asyncio.FIRST_COMPLETED)
            assert lector in listas, "El catálogo no intentó adquirir el candado"
            salud = await cliente.get("/health")
            assert salud.status_code == 200 and salud.json()["height"] == 2
            assert not liberado.is_set(), "/health esperó al candado de la cadena"
            assert not consulta.done(), "El catálogo respondió con el candado retenido"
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
