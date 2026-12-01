"""Aceptación del arnés de confirmación por la CLI y las rutas ASGI locales."""

from collections import Counter
import json
import math
import os
from pathlib import Path
import subprocess
import sys

import httpx
import pytest

from scripts import verificar_prueba
from scripts.experiments import latencia_confirmacion


RAIZ = Path(__file__).resolve().parents[1]
SCRIPT = RAIZ / "scripts" / "experiments" / "latencia_confirmacion.py"


def _ejecutar(*opciones, cwd=RAIZ, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *opciones],
        cwd=cwd,
        env={**(os.environ if env is None else env), "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        timeout=45,
    )


def test_cli_confirma_la_misma_carga_con_y_sin_analitica(tmp_path):
    datos_entorno = tmp_path / "datos-entorno"
    datos_dotenv = tmp_path / "datos-dotenv"
    dotenv = tmp_path / ".env"
    configuracion = f'DATA_DIR="{datos_dotenv.as_posix()}"\nMINING_DIFFICULTY=invalida\n'
    dotenv.write_text(configuracion, encoding="utf-8")
    entorno = {
        **os.environ,
        "DATA_DIR": str(datos_entorno),
        "CONSENSUS": "invalido",
        "PEERS": "127.0.0.1:0",
    }

    resultado = _ejecutar("--bloques", "2", "--tx-por-bloque", "2", cwd=tmp_path, env=entorno)

    assert resultado.returncode == 0, resultado.stderr
    assert not datos_entorno.exists()
    assert not datos_dotenv.exists()
    assert dotenv.read_text(encoding="utf-8") == configuracion
    informe = json.loads(resultado.stdout)
    for nombre in ("sin_analitica", "con_analitica"):
        fase = informe[nombre]
        assert fase["confirmadas"] == 4
        mediana = fase["latencia_ms"]["mediana"]
        p95 = fase["latencia_ms"]["p95"]
        assert math.isfinite(mediana) and math.isfinite(p95)
        assert 0 <= mediana <= p95

    assert sum(informe["sin_analitica"]["consultas_analitica"].values()) == 0
    consultas = informe["con_analitica"]["consultas_analitica"]
    assert set(consultas) <= {"200", "503"}
    assert sum(consultas.values()) == 2 * informe["parametros"]["consultas_analitica_por_bloque"]
    assert consultas.get("200", 0) >= 2


@pytest.mark.parametrize(
    ("bloques", "tx_por_bloque"),
    [(0, 2), (33, 2), (2, 0), (2, 33), (32, 5)],
)
def test_cli_rechaza_carga_fuera_de_los_limites(bloques, tx_por_bloque):
    resultado = _ejecutar("--bloques", str(bloques), "--tx-por-bloque", str(tx_por_bloque))

    assert resultado.returncode == 2, resultado.stderr
    assert not resultado.stdout
    assert "--bloques" in resultado.stderr
    assert "--tx-por-bloque" in resultado.stderr


@pytest.mark.asyncio
@pytest.mark.parametrize("alteracion", ["camino", "otra-hoja"])
async def test_omite_informe_si_la_evidencia_merkle_es_incorrecta(tmp_path, monkeypatch, alteracion):
    bloque = primer_voto = None
    pruebas_alteradas = 0

    class TransporteDeControl(httpx.ASGITransport):
        async def handle_async_request(self, solicitud):
            nonlocal bloque, primer_voto, pruebas_alteradas
            respuesta = await super().handle_async_request(solicitud)
            ruta = solicitud.url.path
            if ruta == "/blocks/mine":
                await respuesta.aread()
                bloque = respuesta.json()["block"]
                primer_voto = None
            if not ruta.endswith("/proof"):
                return respuesta
            await respuesta.aread()
            prueba = respuesta.json()
            assert not verificar_prueba.verificar(prueba, bloque)
            if primer_voto is None:
                primer_voto = prueba
                return respuesta
            if alteracion == "otra-hoja":
                prueba = {**prueba, "leaf": primer_voto["leaf"], "proof": primer_voto["proof"]}
                assert verificar_prueba.verificar_prueba(prueba["leaf"], prueba["proof"],
                                                        prueba["merkle_root"])
            else:
                prueba["proof"][0]["hash"] = "0" * 64
            assert verificar_prueba.verificar(prueba, bloque)
            pruebas_alteradas += 1
            return httpx.Response(200, json=prueba)

    monkeypatch.setattr(latencia_confirmacion.httpx, "ASGITransport", TransporteDeControl)
    with latencia_confirmacion._entorno_temporal(tmp_path):
        with pytest.raises(RuntimeError, match="Evidencia de confirmación PoW inválida"):
            await latencia_confirmacion._medir(1, 2, tmp_path)
    assert pruebas_alteradas == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("alteracion", ["hash", "trabajo"])
async def test_omite_informe_si_el_bloque_pow_es_invalido(tmp_path, monkeypatch, alteracion):
    bloque = None
    pruebas_leidas = 0

    class TransporteDeControl(httpx.ASGITransport):
        async def handle_async_request(self, solicitud):
            nonlocal bloque, pruebas_leidas
            respuesta = await super().handle_async_request(solicitud)
            ruta = solicitud.url.path
            if ruta == "/blocks/mine":
                await respuesta.aread()
                minado = respuesta.json()
                bloque = minado["block"]
                cabecera = bloque["header"]
                bits = cabecera["difficulty"]
                if alteracion == "hash":
                    cabecera["nonce"] += 1
                    assert verificar_prueba.hash_bloque(bloque) != bloque["hash"]
                    assert verificar_prueba.cumple_bits(bloque["hash"], bits)
                else:
                    # Conserva la dificultad y encuentra un nonce que incumpla ese umbral.
                    for _ in range(16):
                        cabecera["nonce"] += 1
                        bloque["hash"] = verificar_prueba.hash_bloque(bloque)
                        if not verificar_prueba.cumple_bits(bloque["hash"], bits):
                            break
                    assert not verificar_prueba.cumple_bits(bloque["hash"], bits)
                    assert verificar_prueba.hash_bloque(bloque) == bloque["hash"]
                return httpx.Response(200, json=minado)

            if ruta.endswith("/proof"):
                await respuesta.aread()
                prueba = respuesta.json()
                prueba["block_hash"] = bloque["hash"]
                assert verificar_prueba.verificar_prueba(
                    prueba["leaf"], prueba["proof"], bloque["header"]["merkle_root"],
                )
                pruebas_leidas += 1
                return httpx.Response(200, json=prueba)
            return respuesta

    monkeypatch.setattr(latencia_confirmacion.httpx, "ASGITransport", TransporteDeControl)
    with latencia_confirmacion._entorno_temporal(tmp_path):
        with pytest.raises(latencia_confirmacion.ConfirmacionInvalida):
            await latencia_confirmacion._medir(1, 2, tmp_path)
    assert pruebas_leidas == 2


@pytest.mark.asyncio
async def test_registra_llegadas_del_lote_antes_de_validar_las_pruebas(tmp_path, monkeypatch):
    tiempo = 0
    lotes = []
    hash_bloque = verificar_prueba.hash_bloque
    cumple_bits = verificar_prueba.cumple_bits
    comprobar_camino = verificar_prueba.verificar_prueba

    class TransporteCronometrado(httpx.ASGITransport):
        async def handle_async_request(self, solicitud):
            nonlocal tiempo
            respuesta = await super().handle_async_request(solicitud)
            ruta = solicitud.url.path
            if ruta == "/transactions":
                tiempo += 0.001
            elif ruta == "/blocks/mine":
                tiempo += 0.020
                await respuesta.aread()
                lotes.append((respuesta.json()["block"]["hash"], []))
            elif ruta.endswith("/proof"):
                tiempo += 0.003
                await respuesta.aread()
                lotes[-1][1].append(("llegada", respuesta.json()["leaf"]))
            return respuesta

    def observar_hash(bloque):
        lotes[-1][1].append(("hash", bloque["hash"]))
        return hash_bloque(bloque)

    def observar_trabajo(digest, bits):
        lotes[-1][1].append(("trabajo", digest))
        return cumple_bits(digest, bits)

    def verificar_con_demora(hoja, camino, raiz):
        nonlocal tiempo
        tiempo += 1
        lotes[-1][1].append(("inclusion", hoja))
        return comprobar_camino(hoja, camino, raiz)

    monkeypatch.setattr(latencia_confirmacion.httpx, "ASGITransport", TransporteCronometrado)
    monkeypatch.setattr(latencia_confirmacion, "perf_counter", lambda: tiempo)
    monkeypatch.setattr(verificar_prueba, "hash_bloque", observar_hash)
    monkeypatch.setattr(verificar_prueba, "cumple_bits", observar_trabajo)
    monkeypatch.setattr(verificar_prueba, "verificar_prueba", verificar_con_demora)
    with latencia_confirmacion._entorno_temporal(tmp_path):
        informe = await latencia_confirmacion._medir(2, 2, tmp_path)

    assert len(lotes) == 4
    for digest, eventos in lotes:
        llegadas = eventos[:2]
        assert [tipo for tipo, _ in llegadas] == ["llegada", "llegada"]
        assert Counter(eventos[2:]) == Counter([
            ("hash", digest), ("trabajo", digest),
            *(("inclusion", hoja) for _, hoja in llegadas),
        ])
    for fase in ("sin_analitica", "con_analitica"):
        assert informe[fase]["confirmadas"] == 4
        assert informe[fase]["latencia_ms"] == {"mediana": 26, "p95": 27}
