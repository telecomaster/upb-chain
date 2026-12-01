"""Regresiones de la ventana histórica del entrenamiento de anomalías por la API."""

from time import time

import pytest
from httpx import ASGITransport, AsyncClient

from ai.anomaly import detector
from ai.anomaly.detector import TransactionAnomalyDetector
from blockchain.core.transaction import Transaction, TransactionType
from blockchain.core.wallet import Wallet
from tests.helpers import make_app


@pytest.fixture
def app_entrenamiento(tmp_path):
    app = make_app(tmp_path, nombre="contexto-historico", peers=[], admin_api_key="")
    try:
        yield app
    finally:
        app.state.node.blockchain.close()


def _cliente(app):
    transporte = ASGITransport(app=app, client=("127.0.0.1", 123))
    return AsyncClient(transport=transporte, base_url="http://127.0.0.1")


async def _admitir(cliente, origen, registros):
    ids = []
    for cartera, segundos, nonce, grupo in registros:
        tx = Transaction(
            TransactionType.DATA_RECORD,
            cartera.address,
            "REGISTRO-SINTETICO",
            {"grupo": grupo},
            timestamp=origen + segundos,
            fee=0,
            nonce=nonce,
        )
        tx.sign(cartera.private_key_hex)
        respuesta = await cliente.post("/transactions", json=tx.to_dict())
        assert respuesta.status_code == 200, respuesta.text
        ids.append(respuesta.json()["tx_id"])
    return ids


async def _confirmar(cliente, ids):
    confirmados = []
    while len(confirmados) < len(ids):
        respuesta = await cliente.post("/blocks/mine")
        assert respuesta.status_code == 200, respuesta.text
        bloque = respuesta.json()["block"]["transactions"]
        assert bloque
        confirmados.extend(tx["tx_id"] for tx in bloque)
    assert confirmados == ids


async def _entrenar(cliente, muestras):
    respuesta = await cliente.post("/ai/train")
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["trained"]
    assert respuesta.json()["samples"] == muestras


@pytest.mark.asyncio
async def test_contexto_historico_conserva_ventana_y_orden_de_confirmadas(
    app_entrenamiento, monkeypatch,
):
    monkeypatch.setattr(TransactionAnomalyDetector, "MIN_SAMPLES", 8)
    a, b, c, d = [Wallet.generate() for _ in range(4)]
    origen = float(int(time()) - 220)
    primero = [(a, 0, 1, "x"), (b, 20, 1, "x"), (c, 80, 1, "y"), (a, 65, 2, "y")]
    segundo = [
        (a, 80, 3, "x"),
        (b, 81, 2, "y"),
        (d, 140, 1, "x"),
        (a, 141, 4, "y"),
        (b, 201, 3, "y"),
        (c, 202, 2, "x"),
    ]
    matrices = []
    ajustar = TransactionAnomalyDetector.fit_features

    def ajuste_observado(self, features):
        matrices.append([fila[-4:] for fila in features])
        return ajustar(self, features)

    monkeypatch.setattr(TransactionAnomalyDetector, "fit_features", ajuste_observado)
    async with _cliente(app_entrenamiento) as cliente:
        await _confirmar(cliente, await _admitir(cliente, origen, primero))
        await _confirmar(cliente, await _admitir(cliente, origen, segundo))
        pendiente = await _admitir(cliente, origen, [(d, 81, 2, "y")])
        await _entrenar(cliente, 11)
        await _confirmar(cliente, pendiente)
        await _entrenar(cliente, 12)

    sin_pendiente = [
        [0, 0, 1, 1],  # Génesis.
        [0, 0, 1, 1],  # A 0.
        [0, 1, 2, 1],  # B 20.
        [0, 0, 1, 0],  # A 65: caduca A 0, queda B 20.
        [0, 1, 2, 1],  # C 80: B 20 está justo en el límite.
        [1, 1, 2, 0],  # A 80: empate de hora entre dos bloques.
        [0, 2, 1, 0],  # B 81: caduca B 20, siguen dos copias de y.
        [0, 1, 2, 1],  # D 140: A 80 y C 80 están justo en el límite.
        [0, 1, 1, 0],  # A 141: caducan ambas filas de t=80.
        [0, 1, 0, 0],  # B 201: queda A 141, sin emisores nuevos.
        [0, 0, 0, 0],  # C 202: caduca A 141 y C se conoce.
    ]
    con_pendiente_confirmada = [
        *sin_pendiente[:7],
        [0, 3, 2, 1],  # D 81 entra después de B 81 por el orden estable.
        [1, 1, 2, 0],  # D 140 conserva su aparición anterior.
        [0, 2, 1, 0],  # A 141 ve dos copias de y en t=81.
        *sin_pendiente[9:],
    ]
    assert matrices == [sin_pendiente, con_pendiente_confirmada]


@pytest.mark.asyncio
@pytest.mark.parametrize("cantidad", [128, 256])
async def test_contexto_historico_acota_trabajo_por_registro(
    app_entrenamiento, monkeypatch, cantidad,
):
    carteras = [Wallet.generate() for _ in range(8)]
    registros = [
        (carteras[i % 8], i / 100, i // 8 + 1, i % 13)
        for i in range(cantidad)
    ]
    operaciones = {"emisor": 0, "payload": 0}

    class Emisor(str):
        def __hash__(self):
            operaciones["emisor"] += 1
            return super().__hash__()

        def __eq__(self, otro):
            operaciones["emisor"] += 1
            return super().__eq__(otro)

    class HuellaPayload(str):
        def __hash__(self):
            operaciones["payload"] += 1
            return super().__hash__()

        def __eq__(self, otro):
            operaciones["payload"] += 1
            return super().__eq__(otro)

    hash_payload = detector._hash_payload
    entrenar = TransactionAnomalyDetector.train

    def entrenamiento_observado(self, transacciones):
        entradas = [
            {**tx, "sender": Emisor(tx["sender"])} if "sender" in tx else tx
            for tx in transacciones
        ]
        return entrenar(self, entradas)

    async with _cliente(app_entrenamiento) as cliente:
        await _confirmar(cliente, await _admitir(cliente, time() - 30, registros))
        monkeypatch.setattr(detector, "_hash_payload", lambda valor: HuellaPayload(hash_payload(valor)))
        monkeypatch.setattr(TransactionAnomalyDetector, "train", entrenamiento_observado)
        await _entrenar(cliente, cantidad + 1)

    # Toda la carga queda dentro de una ventana. La cota deja margen para varias
    # operaciones de tabla por registro, pero detecta un recorrido por cada consulta.
    assert all(total <= 16 * cantidad for total in operaciones.values()), operaciones
