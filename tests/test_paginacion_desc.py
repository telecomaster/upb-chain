"""La paginación del explorador selecciona solo su ventana de bloques (P2-4)."""

import pytest
from httpx import ASGITransport, AsyncClient

from tests.helpers import make_app


class _CadenaObservada(list):
    """Cuenta las referencias de la cadena que se copian al crear segmentos."""

    referencias_copiadas = 0

    def __getitem__(self, posicion):
        resultado = super().__getitem__(posicion)
        if isinstance(posicion, slice):
            self.referencias_copiadas += len(resultado)
        return resultado


@pytest.mark.integration
@pytest.mark.asyncio
async def test_explorador_copia_solo_los_bloques_de_cada_pagina(tmp_path, monkeypatch):
    app = make_app(tmp_path, consensus="pow", peers=[], admin_api_key="")
    blockchain = app.state.node.blockchain
    transporte = ASGITransport(app=app, client=("127.0.0.1", 12345))
    casos = [
        (0, 3, "desc", [6, 5, 4]),
        (2, 3, "desc", [0]),
        (3, 3, "desc", []),
        (0, 0, "desc", []),
        (-2, 2, "desc", [3, 2]),
        (0, -2, "desc", [6, 5, 4, 3, 2]),
        (10 ** 24, 3, "desc", []),
        (0, 3, "asc", [0, 1, 2]),
        (2, 3, "asc", [6]),
        (3, 3, "asc", []),
        (0, 0, "asc", []),
        (-2, 2, "asc", [3, 4]),
        (0, -2, "asc", [0, 1, 2, 3, 4]),
    ]
    try:
        async with AsyncClient(transport=transporte, base_url="http://localhost") as cliente:
            for _ in range(6):
                respuesta = await cliente.post("/blocks/mine")
                assert respuesta.status_code == 200, respuesta.text

            cadena = _CadenaObservada(blockchain.chain)
            monkeypatch.setattr(blockchain, "chain", cadena)
            copias_excesivas = []
            for pagina, tamano, orden, alturas in casos:
                cadena.referencias_copiadas = 0
                parametros = {"page": pagina, "size": tamano, "order": orden}
                respuesta = await cliente.get("/blocks", params=parametros)
                assert respuesta.status_code == 200, respuesta.text
                cuerpo = respuesta.json()
                assert [bloque["header"]["index"] for bloque in cuerpo["blocks"]] == alturas
                assert {k: v for k, v in cuerpo.items() if k != "blocks"} == {
                    **parametros, "total": 7,
                }
                if cadena.referencias_copiadas > len(alturas):
                    copias_excesivas.append((parametros, cadena.referencias_copiadas, len(alturas)))

            assert not copias_excesivas, copias_excesivas
    finally:
        blockchain.close()
