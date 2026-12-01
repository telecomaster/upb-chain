"""Las pantallas y rutas corresponden a la red que sirve cada nodo."""
from fastapi.testclient import TestClient

from tests.helpers import make_app


def test_perfil_academico_verifica_y_reserva_emision_calculada_localmente(tmp_path):
    app = make_app(tmp_path, web_profile="academica")
    cliente = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 5100))
    inicio = cliente.get("/")
    assert inicio.status_code == 200 and 'action="/verify"' in inicio.text
    assert inicio.headers["cache-control"] == "no-store"
    assert cliente.get("/static/verificador.css").status_code == 200
    faltante = "a" * 32
    consulta = cliente.get("/verify", params={"id": faltante.upper()}, follow_redirects=False)
    assert consulta.status_code == 303 and consulta.headers["location"] == f"/verify/{faltante}"
    assert cliente.get(consulta.headers["location"]).status_code == 404
    assert cliente.get("/verify", params={"id": "//otro.example"}).status_code == 400
    assert cliente.get("/emisor").status_code == 200
    remoto = TestClient(app, base_url="http://localhost", client=("192.0.2.5", 5100))
    assert remoto.get("/emisor").status_code == 403
    assert cliente.get("/emisor", headers={"Host": "otro.example"}).status_code == 403
    assert cliente.get("/billetera").status_code == 200
    for ruta in ("/laboratorio", "/laboratorio/panel", "/laboratorio/recompensas",
                 "/ai/anomaly/stats", "/security/attack-simulation", "/contracts/vm"):
        assert cliente.get(ruta).status_code == 404
    assert cliente.post("/ai/train").status_code == 404


def test_perfil_docente_abre_laboratorio_independiente(tmp_path):
    app = make_app(tmp_path, web_profile="laboratorio")
    cliente = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 5100))
    destino = cliente.get("/", follow_redirects=False)
    assert destino.headers["location"] == "/laboratorio"
    assert cliente.get("/laboratorio").status_code == 200
    assert cliente.get("/laboratorio/panel").status_code == 200
    assert cliente.get("/static/laboratorio.js").status_code == 200
    assert cliente.get("/ai/anomaly/stats").status_code == 200
    assert cliente.get("/emisor").status_code == 404
    assert cliente.get("/emisores/upb").status_code == 404
