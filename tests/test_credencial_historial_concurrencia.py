"""Regresiones HTTP del historial de credenciales durante cambios de cadena."""
import asyncio
from threading import Event

import pytest
import pytest_asyncio

from blockchain.core.wallet import Wallet
from tests.helpers import mine_candidate
from tests.test_credentials_chain import (  # noqa: F401  (fixtures y ayudantes)
    _emitir, _minar_api, _registrar, _revocar, client, nodo,
)


pytestmark = pytest.mark.integration


class _CandadoObservado:
    """Avisa al test antes de que el primer lector adquiera el candado real."""

    def __init__(self, candado, al_primer_ingreso):
        self.candado = candado
        self.al_primer_ingreso = al_primer_ingreso
        self.ingreso = Event()

    def __enter__(self):
        if not self.ingreso.is_set():
            self.ingreso.set()
            self.al_primer_ingreso()
        return self.candado.__enter__()

    def __exit__(self, *exc_info):
        return self.candado.__exit__(*exc_info)


@pytest_asyncio.fixture
async def revocacion_pendiente(client, nodo):
    try:
        emisor = Wallet.generate()
        await _registrar(client, emisor)
        emision = await _emitir(client, emisor, Wallet.generate())
        assert emision.status_code == 200
        await _minar_api(client)
        ident = emision.json()["credential_id"]
        revocacion = await _revocar(client, emisor, ident, "Corrección de prueba")
        assert revocacion.status_code == 200
        yield f"/credentials/{ident}/history", emision.json()["tx_id"], revocacion.json()["tx_id"]
    finally:
        nodo.node.blockchain.close()


async def test_historial_no_bloquea_salud(client, nodo, revocacion_pendiente, monkeypatch):
    ruta, _, _ = revocacion_pendiente
    referencia = await client.get(ruta)
    assert referencia.status_code == 200

    cadena = nodo.node.blockchain
    candado = cadena._lock
    bucle = asyncio.get_running_loop()
    tomado = asyncio.Event()
    lector = asyncio.Event()
    soltar = Event()
    liberado = Event()

    def retener():
        with candado:
            bucle.call_soon_threadsafe(tomado.set)
            soltar.wait(3)
            liberado.set()

    observado = _CandadoObservado(candado, lambda: bucle.call_soon_threadsafe(lector.set))
    with monkeypatch.context() as m:
        m.setattr(cadena, "_lock", observado)
        guardia = bucle.run_in_executor(None, retener)
        consulta = None
        try:
            await asyncio.wait_for(tomado.wait(), 5)
            consulta = asyncio.create_task(client.get(ruta))
            await asyncio.wait_for(lector.wait(), 5)
            assert (await client.get("/health")).status_code == 200
            assert not liberado.is_set(), "/health esperó el candado del historial"
        finally:
            soltar.set()
            await guardia
            if consulta is not None:
                respuesta = await asyncio.wait_for(consulta, 5)

    assert respuesta.status_code == 200
    assert respuesta.content == referencia.content


async def test_historial_coherente_durante_confirmacion(client, nodo, revocacion_pendiente, monkeypatch):
    ruta, tx_emision, tx_revocacion = revocacion_pendiente
    cadena = nodo.node.blockchain
    previo = await client.get(ruta)
    bloque = mine_candidate(cadena)
    escritura_terminada = Event()

    def esperar_escritura():
        assert escritura_terminada.wait(5), "La confirmación del bloque no terminó"

    observado = _CandadoObservado(cadena._lock, esperar_escritura)

    def aplicar_bloque():
        try:
            assert observado.ingreso.wait(5), "El historial no intentó leer la cadena"
            return cadena.add_block(bloque)
        finally:
            escritura_terminada.set()

    with monkeypatch.context() as m:
        m.setattr(cadena, "_lock", observado)
        escritura = asyncio.get_running_loop().run_in_executor(None, aplicar_bloque)
        try:
            intercalado = await client.get(ruta)
        finally:
            assert await asyncio.wait_for(escritura, 6) == (True, "OK")
    posterior = await client.get(ruta)

    assert [r.status_code for r in (previo, intercalado, posterior)] == [200, 200, 200]
    antes, durante, despues = (r.json() for r in (previo, intercalado, posterior))
    assert antes["tx_id"] == durante["tx_id"] == despues["tx_id"] == tx_emision
    assert antes["block_index"] == durante["block_index"] == despues["block_index"]
    assert (antes["status"], antes["valid"], antes["pending_revocation"]) == ("CONFIRMED", True, True)
    assert (despues["status"], despues["valid"], despues["pending_revocation"]) == ("REVOKED", False, False)
    assert [evento["event"] for evento in antes["events"]] == ["ISSUED", "REVOKE_PENDING"]
    assert despues["events"] == [antes["events"][0], {
        "event": "REVOKED",
        "block": bloque.header.index,
        "tx_id": tx_revocacion,
        "reason": "Corrección de prueba",
    }]
    assert (antes["confirmations"], despues["confirmations"]) == (1, 2)
    assert durante in (antes, despues), (
        f"Historial intercalado imposible: {durante['status']}, {durante['events']}"
    )
