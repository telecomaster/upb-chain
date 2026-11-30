"""Pruebas de publicación de Open Badges entre directorios de nodos."""

from pathlib import Path

import pytest

from scripts.replicar_openbadges import replicar


def test_replica_local_solo_publica_svg_con_nombre_de_emision(tmp_path):
    emisor, replica, otra = (tmp_path / nombre for nombre in ("emisor", "replica", "otra"))
    for nodo in (emisor, replica, otra):
        nodo.mkdir()
    publicados = emisor / "openbadges"
    publicados.mkdir()
    nombre = "f" * 64 + ".svg"
    (publicados / nombre).write_bytes(b"svg firmado")
    (publicados / ".incompleto").write_bytes(b"escritura en curso")
    (publicados / ("a" * 64 + ".svg")).mkdir()
    config = {"origen": emisor, "destinos": [replica, otra]}

    replicar(config)
    replicar(config)

    for nodo in (replica, otra):
        assert [archivo.name for archivo in (nodo / "openbadges").iterdir()] == [nombre]
        assert (nodo / "openbadges" / nombre).read_bytes() == b"svg firmado"


def test_replica_preserva_svg_publicado_y_rellena_otra_copia(tmp_path):
    emisor, replica, otra = (tmp_path / nombre for nombre in ("emisor", "replica", "otra"))
    for nodo in (emisor, replica, otra):
        (nodo / "openbadges").mkdir(parents=True)
    nombre = Path("1" * 64 + ".svg")
    (emisor / "openbadges" / nombre).write_bytes(b"conflicto")
    previo = replica / "openbadges" / nombre
    previo.write_bytes(b"svg firmado original")

    with pytest.raises(ValueError, match="Conflicto de SVG inmutable"):
        replicar({"origen": emisor, "destinos": [replica, otra]})

    assert list(previo.parent.iterdir()) == [previo]
    assert previo.read_bytes() == b"svg firmado original"
    assert (otra / "openbadges" / nombre).read_bytes() == b"conflicto"
