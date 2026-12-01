"""La lectura de cuentas permite que la API responda mientras la cadena está ocupada."""
import asyncio
from threading import Event

import pytest

from blockchain.core.wallet import Wallet
from tests.test_accounts import _emitir_tokens, _minar, client, nodo
from tests.test_cuenta_nonce_pendientes import _enviar_voto


@pytest.mark.integration
@pytest.mark.asyncio
async def test_cuenta_deja_responder_salud_con_la_cadena_ocupada(client, nodo, monkeypatch):
    cadena = nodo.node.blockchain
    try:
        titular, desconocida = Wallet.generate(), Wallet.generate()
        await _emitir_tokens(client, titular.address, 120)
        await _enviar_voto(client, titular, 1)
        await _minar(client)
        await _enviar_voto(client, titular, 2)
        await _enviar_voto(client, titular, 3)

        bucle = asyncio.get_running_loop()
        candado_tomado = asyncio.Event()
        consulta_iniciada = asyncio.Event()
        soltar = Event()
        consultar = cadena.account_info

        def retener_cadena():
            with cadena._lock:
                bucle.call_soon_threadsafe(candado_tomado.set)
                return soltar.wait(5)

        def observar_consulta(direccion):
            bucle.call_soon_threadsafe(consulta_iniciada.set)
            return consultar(direccion)

        async def consultar_cuenta():
            await asyncio.wait_for(candado_tomado.wait(), timeout=10)
            return await client.get(f"/accounts/{titular.address}")

        with monkeypatch.context() as parche:
            parche.setattr(cadena, "account_info", observar_consulta)
            retencion = bucle.run_in_executor(None, retener_cadena)
            consulta = asyncio.create_task(consultar_cuenta())
            try:
                await asyncio.wait_for(consulta_iniciada.wait(), timeout=10)
                salud = await client.get("/health")
                consulta_en_espera = not consulta.done()
            finally:
                soltar.set()
                await asyncio.gather(retencion, consulta, return_exceptions=True)

        assert salud.status_code == 200
        assert salud.json()["height"] == 1
        cuenta = consulta.result()
        assert cuenta.status_code == 200
        assert cuenta.json() == {
            "address": titular.address, "balance": 120, "height": 1, "nonce": 1, "next_nonce": 4,
        }

        vacia = await client.get(f"/accounts/{desconocida.address}")
        assert vacia.status_code == 200
        assert vacia.json() == {
            "address": desconocida.address, "balance": 0, "height": 1, "nonce": 0, "next_nonce": 1,
        }
        assert retencion.result(), "/health esperó a que se liberara el candado de la cadena"
        assert consulta_en_espera, "la cuenta respondió con el candado de la cadena retenido"
    finally:
        cadena.close()
