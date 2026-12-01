"""La analítica usa una vista mínima y coherente durante una reorganización."""
import asyncio
import threading

import pytest
from httpx import ASGITransport, AsyncClient

from blockchain.core.block import Block
from blockchain.core.transaction import (
    create_credential_transaction,
    create_issuer_register_transaction,
    create_vote_transaction,
)
from blockchain.core.wallet import Wallet
from tests.helpers import make_app, mine_and_add


def _confirmar(cadena, transaccion):
    ok, motivo = cadena.add_transaction(transaccion)
    assert ok, motivo
    ok, motivo = mine_and_add(cadena)
    assert ok, motivo


def _minar_credencial(cadena, autoridad, estudiante, institucion):
    emisor = Wallet.generate()
    _confirmar(cadena, create_issuer_register_transaction(
        autoridad.address, emisor.address, institucion, autoridad.private_key_hex, nonce=1,
    ))
    _confirmar(cadena, create_credential_transaction(
        emisor.address, estudiante.address, {
            "student_name": "Estudiante de prueba",
            "program": "IA",
            "degree": "Licenciatura",
            "issue_date": "2026-01-02",
            "credential_type": "DEGREE",
        }, emisor.private_key_hex, nonce=1,
    ))
    return emisor.address


@pytest.mark.integration
@pytest.mark.asyncio
async def test_analitica_sin_serializar_bloques_durante_reorganizacion(tmp_path, monkeypatch):
    autoridad, estudiante = Wallet.generate(), Wallet.generate()
    app = make_app(tmp_path, "analitica", autoridad=autoridad, consensus="pow", peers=[])
    fuente = make_app(tmp_path, "fuente", autoridad=autoridad, consensus="pow", peers=[])
    nodo = app.state.node
    cadena = nodo.blockchain
    cadena_fuente = fuente.state.node.blockchain

    try:
        emisor_anterior = _minar_credencial(cadena, autoridad, estudiante, "UPB")
        emisor_nuevo = _minar_credencial(cadena_fuente, autoridad, estudiante, "UMSS")
        _confirmar(cadena_fuente, create_vote_transaction(
            estudiante.address, "eleccion-analitica", "A", estudiante.private_key_hex, nonce=1,
        ))
        rama_nueva = [bloque.to_dict() for bloque in cadena_fuente.chain]

        analizar = nodo.chain_analytics.analyze
        serializar = Block.to_dict
        loop = asyncio.get_running_loop()
        iniciado = asyncio.Event()
        continuar = threading.Event()
        serializados = []
        campos_por_informe = []

        def observar_serializacion(bloque):
            serializados.append(bloque.header.index)
            return serializar(bloque)

        def analizar_con_pausa(vistas, **argumentos):
            campos_por_informe.append([
                (set(vista), set(vista["header"])) for vista in vistas
            ])
            if len(campos_por_informe) == 1:
                loop.call_soon_threadsafe(iniciado.set)
                assert continuar.wait(timeout=15), "No se liberó el informe de prueba"
            return analizar(vistas, **argumentos)

        monkeypatch.setattr(Block, "to_dict", observar_serializacion)
        monkeypatch.setattr(nodo.chain_analytics, "analyze", analizar_con_pausa)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as cliente:
            informe = asyncio.create_task(cliente.get("/ai/analytics"))
            try:
                await asyncio.wait_for(iniciado.wait(), timeout=10)
                serializados_antes = list(serializados)
                ok, motivo = cadena.replace_chain(rama_nueva)
                assert ok, motivo
                # La reorganización tiene su propia serialización para persistir la rama.
                serializados.clear()

                ocupado = await asyncio.wait_for(cliente.get("/ai/analytics"), timeout=10)
                assert ocupado.status_code == 503
                assert ocupado.headers["Retry-After"] == "1"
            finally:
                continuar.set()
                anterior = await asyncio.wait_for(informe, timeout=10)

            assert anterior.status_code == 200, anterior.text
            actual = await asyncio.wait_for(cliente.get("/ai/analytics"), timeout=10)
            assert actual.status_code == 200, actual.text

        datos_anteriores, datos_actuales = anterior.json(), actual.json()
        assert datos_anteriores["chain_height"] == 2
        assert datos_anteriores["total_transactions"] == 3
        assert datos_anteriores["top_senders"] == [[autoridad.address, 1], [emisor_anterior, 1]]
        assert datos_anteriores["credential_stats"]["top_institutions"] == {"UPB": 1}
        assert datos_actuales["chain_height"] == 3
        assert datos_actuales["total_transactions"] == 4
        assert datos_actuales["top_senders"] == [
            [autoridad.address, 1], [emisor_nuevo, 1], [estudiante.address, 1],
        ]
        assert datos_actuales["credential_stats"]["top_institutions"] == {"UMSS": 1}
        assert (serializados_antes, serializados) == ([], [])
        campos_minimos = ({"header", "transactions"}, {"timestamp"})
        assert campos_por_informe == [[campos_minimos] * 3, [campos_minimos] * 4]
    finally:
        cadena.close()
        cadena_fuente.close()
