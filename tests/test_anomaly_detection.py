"""Tests de P1-6: dataset etiquetado, evaluación, modelo persistido y alertas ANOMALY."""
import os

os.environ.setdefault("NODE_PORT", "0")

import asyncio
import copy
import sys
import threading
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sklearn.ensemble import IsolationForest

from ai.anomaly.dataset import extraer_matriz, generar_dataset
from ai.anomaly.detector import BlockAnomalyDetector, TransactionAnomalyDetector
from blockchain.core.transaction import Transaction, TransactionType
from blockchain.core.wallet import Wallet
from tests.helpers import make_app

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from evaluar_anomalias import evaluar  # noqa: E402

PEQUENO = dict(dias=6, tx_normales_por_dia=120, episodios_por_ataque=2)


@pytest.fixture
def fastapi(tmp_path):
    """App propia (create_app) con datos en tmp_path."""
    return make_app(tmp_path)


@pytest.fixture
def node(fastapi):
    return fastapi.state.node


@pytest_asyncio.fixture
async def client(fastapi):
    async with AsyncClient(transport=ASGITransport(app=fastapi), base_url="http://127.0.0.1") as ac:
        yield ac


def test_generador_determinista_por_semilla():
    a = generar_dataset(3, **PEQUENO)
    b = generar_dataset(3, **PEQUENO)
    c = generar_dataset(4, **PEQUENO)
    assert [(r.tx, r.label, r.attack) for r in a] == [(r.tx, r.label, r.attack) for r in b]
    assert [r.tx for r in a] != [r.tx for r in c]
    assert {r.attack for r in a} >= {"spam_burst", "replay", "new_address_flood", "huge_payload"}


def test_evaluacion_devuelve_metricas_en_rango():
    res = evaluar(seed=3, **PEQUENO)
    for b in [res["global"], *res["por_ataque"].values()]:
        for modelo in ("iforest", "heuristica"):
            for k, v in b[modelo].items():
                assert 0.0 <= v <= 1.0, (modelo, k, v)


def test_regla_hora_nocturna_corregida():
    # 02:00 hora de Bolivia (UTC-4) = 06:00 UTC del 2026-01-06
    ts_noche = 1767585600.0 + 86400 + 2 * 3600
    ts_dia = ts_noche + 10 * 3600
    det = TransactionAnomalyDetector()
    fn = lambda ts: det._heuristic_score(det.base_features({"payload": {}, "fee": 1, "timestamp": ts}))
    assert fn(ts_noche) == pytest.approx(0.1)
    assert fn(ts_dia) == 0.0
    assert det.base_features({"payload": {}, "fee": 3, "timestamp": ts_noche})[2] == 2   # fee int, hora de La Paz


def test_modelo_guardar_cargar_mismas_predicciones(tmp_path):
    regs = generar_dataset(5, **PEQUENO)
    det = TransactionAnomalyDetector()
    assert det.train([r.tx for r in regs])["trained"]
    ruta = tmp_path / "models" / "tx_iforest.joblib"
    det.save(ruta)
    otro = TransactionAnomalyDetector()
    assert otro.load(ruta)
    for r in regs[::17]:
        a, b = det.predict(r.tx), otro.predict(r.tx)
        assert (a.score, a.is_anomaly) == (b.score, b.is_anomaly)
    assert not TransactionAnomalyDetector().load(tmp_path / "no_existe.joblib")


def test_predict_no_muta_el_contexto():
    det = TransactionAnomalyDetector()
    tx = generar_dataset(1, **PEQUENO)[0].tx
    antes = det.extract_features(tx)
    det.predict(tx)
    det.predict(tx)
    assert det.extract_features(tx) == antes


def test_get_block_no_muta_detector(tmp_path):
    det = BlockAnomalyDetector()
    bloque = {"hash": "ab" * 32, "header": {"timestamp": 100.0, "difficulty": 1}, "transactions": []}
    det.record_block(bloque)
    snap = (list(det._block_times), list(det._block_sizes))
    det.peek_block(bloque)
    assert (det._block_times, det._block_sizes) == snap


@pytest.mark.asyncio
async def test_get_blocks_dos_veces_no_cambia_estado(client, node):
    det = node.block_anomaly_detector
    antes = (list(det._block_times), list(det._block_sizes))
    for _ in range(2):
        r = await client.get("/blocks/0")
        assert r.status_code == 200 and "anomaly" in r.json()
    assert (det._block_times, det._block_sizes) == antes


@pytest.mark.asyncio
async def test_tx_marcada_genera_alerta_anomaly_por_api(client, node):
    # Umbral bajo: un payload gigante (0,4 en la heurística) basta para marcarla.
    node.tx_anomaly_detector = TransactionAnomalyDetector(threshold=0.3)
    w = Wallet.generate()
    antes = len([a for a in node.security_monitor.get_alerts(limit=100000) if a["event_type"] == "ANOMALY"])
    tx = Transaction(type=TransactionType.DATA_RECORD, sender=w.address, recipient="DEST",
                     payload={"blob": "x" * 20000}, nonce=1)
    tx.sign(w.private_key_hex)
    body = {"type": tx.type.value, "sender": tx.sender, "recipient": tx.recipient, "payload": tx.payload,
            "fee": tx.fee, "timestamp": tx.timestamp, "signature": tx.signature,
            "public_key": tx.public_key, "nonce": tx.nonce}
    r = await client.post("/transactions", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["anomaly"]["is_anomaly"] is True
    alertas = [a for a in node.security_monitor.get_alerts(limit=100000) if a["event_type"] == "ANOMALY"]
    assert len(alertas) == antes + 1
    assert alertas[-1]["metadata"]["tx_id"] == tx.tx_id
    # y se ve en el endpoint público
    r2 = await client.get("/security/alerts")
    assert any(a["event_type"] == "ANOMALY" for a in r2.json()["alerts"])


def _registro_firmado(firmante, nonce, indice):
    tx = Transaction(
        type=TransactionType.DATA_RECORD, sender=firmante.address, recipient="REGISTRO-SINTETICO",
        payload={"indice": indice}, fee=0, nonce=nonce,
    )
    tx.sign(firmante.private_key_hex)
    return tx.to_dict()


async def _confirmar_registros(client, node, cantidad):
    firmantes = [Wallet.generate(), Wallet.generate()]
    for i in range(cantidad):
        tx = _registro_firmado(firmantes[i % 2], i // 2 + 1, i)
        respuesta = await client.post("/transactions", json=tx)
        assert respuesta.status_code == 200, respuesta.text
    confirmadas = 0
    while confirmadas < cantidad:
        respuesta = await client.post("/blocks/mine", headers=_admin_headers(node))
        assert respuesta.status_code == 200, respuesta.text
        lote = len(respuesta.json()["block"]["transactions"])
        assert lote > 0
        confirmadas += lote
    assert confirmadas == cantidad


def _pausar_ajuste(monkeypatch):
    ciclo = asyncio.get_running_loop()
    iniciado = asyncio.Event()
    liberar = threading.Event()
    ajuste = IsolationForest.fit

    def ajustar(estimador, *args, **kwargs):
        ciclo.call_soon_threadsafe(iniciado.set)
        liberar.wait(timeout=3)
        return ajuste(estimador, *args, **kwargs)

    monkeypatch.setattr(IsolationForest, "fit", ajustar)
    return iniciado, liberar


def _comprobar_modelo_guardado(node, muestras):
    detector = TransactionAnomalyDetector()
    assert detector.load(node.anomaly_model_path)
    assert detector.get_stats()["training_samples"] == muestras


@pytest.mark.asyncio
async def test_ai_train_guarda_modelo_y_se_carga(client, node, monkeypatch):
    monkeypatch.setattr(TransactionAnomalyDetector, "MIN_SAMPLES", 4)
    await _confirmar_registros(client, node, 4)
    r = await client.post("/ai/train", headers=_admin_headers(node))
    assert r.status_code == 200, r.text
    assert r.json()["trained"] is True
    assert r.json()["model_path"] == str(node.anomaly_model_path)
    _comprobar_modelo_guardado(node, r.json()["samples"])


@pytest.mark.asyncio
async def test_ai_train_permite_salud_y_limita_trabajo_por_nodo(client, node, tmp_path, monkeypatch):
    await _confirmar_registros(client, node, TransactionAnomalyDetector.MIN_SAMPLES)
    otra_app = make_app(tmp_path, nombre="otro-nodo")
    iniciado, liberar = _pausar_ajuste(monkeypatch)
    cabeceras = _admin_headers(node)
    tarea = asyncio.create_task(client.post("/ai/train", headers=cabeceras))
    try:
        await asyncio.wait_for(iniciado.wait(), timeout=5)
        salud = await client.get("/health")
        assert salud.status_code == 200 and salud.json()["status"] == "ok"
        assert not tarea.done(), "La sonda de salud respondió después del entrenamiento"

        stats = await client.get("/ai/anomaly/stats")
        assert stats.json()["is_trained"] is False
        firmante = Wallet.generate()
        registro = _registro_firmado(firmante, 1, 1000)
        admitida = await client.post("/transactions", json=registro)
        assert admitida.status_code == 200, admitida.text

        ocupada = await client.post("/ai/train", headers=cabeceras)
        assert ocupada.status_code == 503
        assert ocupada.headers["Retry-After"] == "1"

        async with AsyncClient(transport=ASGITransport(app=otra_app), base_url="http://127.0.0.1") as otro:
            independiente = await otro.post("/ai/train", headers=_admin_headers(otra_app.state.node))
            assert independiente.status_code == 200
            assert independiente.json()["reason"] == "insufficient_data"
        assert not tarea.done()
    finally:
        liberar.set()
        respuesta = await asyncio.wait_for(tarea, timeout=5)

    assert respuesta.status_code == 200 and respuesta.json()["trained"] is True
    stats = await client.get("/ai/anomaly/stats")
    assert stats.json()["training_samples"] == respuesta.json()["samples"]
    _comprobar_modelo_guardado(node, respuesta.json()["samples"])
    siguiente = await client.post("/transactions", json=_registro_firmado(firmante, 2, 1001))
    assert siguiente.status_code == 200, siguiente.text
    assert siguiente.json()["anomaly"]["features"]["sender_rate"] == 1


@pytest.mark.asyncio
async def test_ai_train_conserva_cupo_y_publica_tras_cancelar(client, node, monkeypatch):
    monkeypatch.setattr(TransactionAnomalyDetector, "MIN_SAMPLES", 4)
    await _confirmar_registros(client, node, 4)
    iniciado, liberar = _pausar_ajuste(monkeypatch)
    cabeceras = _admin_headers(node)
    tarea = asyncio.create_task(client.post("/ai/train", headers=cabeceras))

    try:
        await asyncio.wait_for(iniciado.wait(), timeout=5)
        assert not tarea.done()
        tarea.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(tarea, timeout=5)

        ocupada = await client.post("/ai/train", headers=cabeceras)
        assert ocupada.status_code == 503
        assert ocupada.headers["Retry-After"] == "1"
        assert not node.anomaly_model_path.exists()
    finally:
        liberar.set()
        if not tarea.done():
            await asyncio.wait_for(tarea, timeout=5)

    async def esperar_publicacion():
        while True:
            stats = (await client.get("/ai/anomaly/stats")).json()
            if stats["is_trained"]:
                return stats["training_samples"]
            await asyncio.sleep(0.01)

    muestras = await asyncio.wait_for(esperar_publicacion(), timeout=5)
    _comprobar_modelo_guardado(node, muestras)
    reentrenada = await client.post("/ai/train", headers=cabeceras)
    assert reentrenada.status_code == 200
    assert reentrenada.json()["samples"] == muestras


@pytest.mark.asyncio
async def test_ai_train_conserva_modelo_si_falla_guardado(client, fastapi, node, monkeypatch):
    monkeypatch.setattr(TransactionAnomalyDetector, "MIN_SAMPLES", 4)
    await _confirmar_registros(client, node, 4)
    cabeceras = _admin_headers(node)
    previo = await client.post("/ai/train", headers=cabeceras)
    assert previo.status_code == 200 and previo.json()["trained"] is True
    muestras = previo.json()["samples"]
    modelo_previo = node.anomaly_model_path.read_bytes()
    await _confirmar_registros(client, node, 1)

    reemplazar = Path.replace

    def fallar_reemplazo(origen, destino):
        if destino == node.anomaly_model_path:
            raise OSError("Fallo sintético al guardar el modelo")
        return reemplazar(origen, destino)

    transporte = ASGITransport(app=fastapi, raise_app_exceptions=False)
    async with AsyncClient(transport=transporte, base_url="http://127.0.0.1") as ac:
        with monkeypatch.context() as parche:
            parche.setattr(Path, "replace", fallar_reemplazo)
            fallida = await ac.post("/ai/train", headers=cabeceras)
        assert fallida.status_code == 500

    assert node.anomaly_model_path.read_bytes() == modelo_previo
    stats = await client.get("/ai/anomaly/stats")
    assert stats.json()["training_samples"] == muestras
    reintento = await client.post("/ai/train", headers=cabeceras)
    assert reintento.status_code == 200 and reintento.json()["samples"] == muestras + 1
    _comprobar_modelo_guardado(node, muestras + 1)


def _admin_headers(node):
    key = node.settings.admin_api_key
    return {"X-API-Key": key} if key else {}
