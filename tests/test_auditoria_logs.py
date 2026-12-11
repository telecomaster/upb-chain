"""Comprueba la ruta de las alertas que evalúa MON-003."""

import logging
import os
from types import SimpleNamespace

import pytest

from security.hardening import HardeningAuditor


@pytest.mark.parametrize(("ruta", "esperado"), [
    ("consola", "MANUAL"),
    ("archivo_directo", "PASS"),
    ("archivo_heredado", "PASS"),
    ("archivo_desvinculado", "MANUAL"),
    ("propagacion_cortada", "MANUAL"),
    ("umbral_del_handler", "MANUAL"),
    ("filtro", "MANUAL"),
    ("monitor_desactivado", "FAIL"),
])
def test_persistencia_del_monitor(ruta, esperado, monkeypatch, tmp_path):
    monitor = logging.getLogger("upb_chain.security.monitor")
    padre = logging.getLogger("upb_chain.security")
    monkeypatch.setattr(monitor, "_cache", {})
    monkeypatch.setattr(monitor, "level", logging.WARNING)
    monkeypatch.setattr(monitor, "disabled", ruta == "monitor_desactivado")
    monkeypatch.setattr(monitor, "propagate", ruta != "propagacion_cortada")
    monkeypatch.setattr(padre, "propagate", False)
    archivo = logging.FileHandler(tmp_path / "seguridad.log", encoding="utf-8")
    try:
        if ruta == "archivo_desvinculado":
            descriptor = archivo.stream.fileno()
            modo = os.fstat(descriptor).st_mode
            fstat = os.fstat
            monkeypatch.setattr(os, "fstat", lambda fd: (
                SimpleNamespace(st_mode=modo, st_nlink=0)
                if fd == descriptor else fstat(fd)
            ))
        archivo.setLevel(logging.ERROR if ruta == "umbral_del_handler" else logging.WARNING)
        if ruta == "filtro":
            archivo.addFilter(logging.Filter("otro.modulo"))
        monkeypatch.setattr(monitor, "handlers", [archivo] if ruta == "archivo_directo" else [])
        handlers_padre = [archivo]
        if ruta == "archivo_directo":
            handlers_padre = []
        elif ruta == "consola":
            handlers_padre = [logging.StreamHandler()]
        monkeypatch.setattr(padre, "handlers", handlers_padre)
        auditor = HardeningAuditor()
        auditor.checks = [c for c in auditor.checks if c.id == "MON-003"]
        assert auditor.run_audit()["items"][0]["status"] == esperado
    finally:
        archivo.close()
