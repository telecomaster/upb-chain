"""Comprueba el servicio local de docencia y dos restauraciones independientes."""

from contextlib import closing
import re
import sqlite3
from threading import Thread
from wsgiref.simple_server import make_server

import httpx
import pytest

from scripts.preparar_docencia import generar
from scripts.servir_docencia import Docencia
from scripts.verificar_prueba import verificar


@pytest.mark.integration
def test_docencia_consulta_cadena_real_y_limita_ingreso(tmp_path):
    ejercicio = tmp_path / "inicial"
    origen = "http://127.0.0.1:8082"
    generar(ejercicio, origen)
    datos = ejercicio / "chain.db"
    contenido = datos.read_bytes()
    app = Docencia(ejercicio)
    with make_server("127.0.0.1", 0, app) as servidor:
        hilo = Thread(target=servidor.serve_forever)
        hilo.start()
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{servidor.server_port}", trust_env=False,
                              timeout=2) as cliente:
                segundo_id = _ejercicios(cliente)
                for ruta in ("/emisor", "/billetera", "/laboratorio/panel", "/network", "/docs",
                             "/security/attack-simulation", "/blocks/mine", "/chain.db", "/docencia.json"):
                    assert cliente.get(ruta).status_code == 404, ruta
                for metodo in ("POST", "PUT", "DELETE"):
                    assert cliente.request(metodo, f"/verify/{segundo_id}").status_code == 405
                assert datos.read_bytes() == contenido
                assert {r.name for r in ejercicio.iterdir()} == {"chain.db", "docencia.json"}
                with closing(sqlite3.connect(app.ubicacion, uri=True)) as base:
                    with pytest.raises(sqlite3.OperationalError, match="readonly"):
                        base.execute("DELETE FROM blocks")
                with closing(sqlite3.connect(datos)) as base:
                    # La copia de prueba representa ahora el prefijo anterior a la revocación.
                    base.execute("DELETE FROM blocks WHERE height = 3")
                    base.commit()
                pagina = cliente.get(f"/verify/{segundo_id}")
                assert pagina.status_code == 200 and "Válida en la práctica" in pagina.text
        finally:
            servidor.shutdown()
            hilo.join(timeout=5)


def _ejercicios(cliente):
    inicio = cliente.get("/")
    assert inicio.status_code == 200
    assert cliente.get("/consensus").json()["mode"] == "pow"
    ids = re.findall(r'href="/verify/([a-f0-9]{32})"', inicio.text)
    assert len(set(ids)) == 2
    for cid, veredicto in zip(ids, ("Válida", "Revocada"), strict=True):
        consulta = cliente.get("/verify", params={"id": cid.upper()})
        assert consulta.status_code == 303 and consulta.headers["location"] == f"/verify/{cid}"
        pagina = cliente.get(consulta.headers["location"])
        assert pagina.status_code == 200 and f"{veredicto} en la práctica" in pagina.text
        qr = cliente.get(f"/qr/{cid}.png")
        assert qr.headers["content-type"] == "image/png" and qr.content.startswith(b"\x89PNG")
        enlace = re.search(r'href="(/tx/[a-f0-9]{64}/proof)"', pagina.text)[1]
        prueba = cliente.get(enlace).json()
        bloque = cliente.get(f"/blocks/{prueba['block_index']}").json()
        assert verificar(prueba, bloque) == []
        assert len(prueba["proof"]) == 1
        assert cliente.head(f"/verify/{cid}").status_code == 200
    assert cliente.get("/verify", params={"id": "//otro.example"}).status_code == 400
    assert cliente.get("/verify/" + "0" * 32).status_code == 404
    return ids[1]


def test_regeneracion_docente_y_origen_qr(tmp_path, monkeypatch):
    from scripts import servir_docencia

    origen = "http://127.0.0.1:8082"
    urls = []
    codificar = servir_docencia.qrcode.make

    def observar_qr(url):
        urls.append(url)
        return codificar(url)

    monkeypatch.setattr(servir_docencia.qrcode, "make", observar_qr)
    for nombre in ("inicial", "restaurada"):
        destino = tmp_path / nombre
        generar(destino, origen)
        with make_server("127.0.0.1", 0, Docencia(destino)) as servidor:
            hilo = Thread(target=servidor.serve_forever)
            hilo.start()
            try:
                with httpx.Client(base_url=f"http://127.0.0.1:{servidor.server_port}", trust_env=False,
                                  timeout=2) as cliente:
                    segundo_id = _ejercicios(cliente)
                    assert len(urls) == 2 and urls[1] == f"{origen}/verify/{segundo_id}"
                    # El origen fijo se comprueba aparte. Aquí seguimos las dos rutas
                    # codificadas por el QR a través del puerto efímero de la prueba.
                    for url, veredicto in zip(urls, ("Válida", "Revocada"), strict=True):
                        respuesta = cliente.get(httpx.URL(url).path)
                        assert respuesta.status_code == 200 and veredicto in respuesta.text
            finally:
                servidor.shutdown()
                hilo.join(timeout=5)
        urls.clear()
        with pytest.raises(FileExistsError):
            generar(destino, origen)
