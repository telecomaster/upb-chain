"""El total activo del informe coincide con los veredictos del verificador."""
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from ai.analytics import chain_stats
from blockchain.contracts import credential
from blockchain.contracts.credential import credential_id_of_tx
from blockchain.core.transaction import (
    create_credential_transaction,
    create_revoke_transaction,
)
from blockchain.core.wallet import Wallet
from tests.helpers import make_app


@pytest.mark.asyncio
async def test_analitica_cuenta_solo_credenciales_confirmadas_vigentes(tmp_path):
    autoridad, emisor, estudiante = (Wallet.generate() for _ in range(3))
    app = make_app(tmp_path, autoridad=autoridad, consensus="pow", peers=[])

    def emitir(nombre, nonce, vencimiento=None):
        datos = {"student_name": "Estudiante de prueba", "degree": nombre,
                 "issue_date": "2000-01-01", "program": "IA", "credential_type": "DEGREE"}
        if vencimiento is not None:
            datos["expiry_date"] = vencimiento
        return create_credential_transaction(
            emisor.address, estudiante.address, datos, emisor.private_key_hex, nonce=nonce,
        ).to_dict()

    futuro = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
    pasada = "2000-01-02T00:00:00-04:00"
    emisiones = [emitir("Diploma vencido", 1, pasada), emitir("Diploma vigente", 2, futuro),
                 emitir("Diploma sin vencimiento", 3)]
    vencido, vigente, sin_vencimiento = map(credential_id_of_tx, emisiones)
    revocaciones = [create_revoke_transaction(emisor.address, id_credencial, "Prueba",
                                             emisor.private_key_hex, nonce=nonce).to_dict()
                    for nonce, id_credencial in enumerate((vencido, vigente), start=4)]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
        async def consultar(id_credencial):
            r = await cliente.get(f"/credentials/verify/{id_credencial}")
            assert r.status_code == 200, r.text
            return r.json()

        async def analitica():
            r = await cliente.get("/ai/analytics")
            assert r.status_code == 200, r.text
            return r.json()["credential_stats"]

        async def admitir(transacciones):
            for transaccion in transacciones:
                r = await cliente.post("/transactions", json=transaccion)
                assert r.status_code == 200, r.text

        async def confirmar():
            r = await cliente.post("/blocks/mine", json={})
            assert r.status_code == 200, r.text

        r = await cliente.post("/credentials/issuers",
                               json={"issuer_address": emisor.address, "institution_code": "UPB"})
        assert r.status_code == 200, r.text
        await confirmar()
        await admitir(emisiones)
        assert (await consultar(vigente))["status"] == "PENDING"
        pendientes = await analitica()

        await confirmar()
        estados = [await consultar(credencial) for credencial in (vencido, vigente, sin_vencimiento)]
        assert [(estado["status"], estado["valid"]) for estado in estados] == [
            ("EXPIRED", False), ("CONFIRMED", True), ("CONFIRMED", True),
        ]
        confirmadas = await analitica()

        await admitir(revocaciones)
        estado = await consultar(vigente)
        assert estado["valid"] and estado["pending_revocation"]
        revocacion_pendiente = await analitica()

        await confirmar()
        assert (await consultar(vencido))["status"] == "REVOKED"
        assert (await consultar(vigente))["status"] == "REVOKED"
        revocadas = await analitica()

    assert pendientes == {"issued": 0, "revoked": 0, "active": 0, "top_institutions": {},
                          "top_programs": {}, "local_verifications": 1}
    historico = {"issued": 3, "top_institutions": {"UPB": 3}, "top_programs": {"IA": 3}}
    assert [confirmadas, revocacion_pendiente, revocadas] == [
        {**historico, "revoked": 0, "active": 2, "local_verifications": 4},
        {**historico, "revoked": 0, "active": 2, "local_verifications": 5},
        {**historico, "revoked": 2, "active": 1, "local_verifications": 7},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("vencimiento", ["2030-03-15", "2030-03-14T20:00:00-04:00"],
                         ids=["fecha-local", "instante-con-zona"])
async def test_analitica_refleja_vencimiento_sin_confirmar_otro_bloque(
    tmp_path, monkeypatch, vencimiento,
):
    import datetime as modulo_datetime

    instante = datetime.fromisoformat(vencimiento).timestamp()
    tipo_informe = chain_stats.ChainReport

    class Reloj(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(instante, tz=tz)

    autoridad, emisor, estudiante = (Wallet.generate() for _ in range(3))
    app = make_app(tmp_path, autoridad=autoridad, consensus="pow", peers=[])
    emision = create_credential_transaction(
        emisor.address, estudiante.address,
        {"student_name": "Estudiante de prueba", "degree": "Diploma con vigencia",
         "issue_date": "2000-01-01", "credential_type": "DEGREE", "program": "IA",
         "expiry_date": vencimiento},
        emisor.private_key_hex, nonce=1,
    ).to_dict()
    id_credencial = credential_id_of_tx(emision)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as cliente:
        registro = await cliente.post("/credentials/issuers",
                                      json={"issuer_address": emisor.address, "institution_code": "UPB"})
        assert registro.status_code == 200, registro.text
        assert (await cliente.post("/blocks/mine", json={})).status_code == 200
        admision = await cliente.post("/transactions", json=emision)
        assert admision.status_code == 200, admision.text
        assert (await cliente.post("/blocks/mine", json={})).status_code == 200

        resultados = []
        with monkeypatch.context() as reloj:
            reloj.setattr(modulo_datetime, "datetime", Reloj)
            reloj.setattr(credential, "datetime", Reloj, raising=False)
            reloj.setattr(chain_stats, "ChainReport", lambda: tipo_informe(generated_at=instante))
            for momento in (instante, instante + 1):
                instante = momento
                verificacion = await cliente.get(f"/credentials/verify/{id_credencial}")
                informe = await cliente.get("/ai/analytics")
                assert verificacion.status_code == 200, verificacion.text
                assert informe.status_code == 200, informe.text
                datos = informe.json()
                resultados.append((verificacion.json()["status"], datos["chain_height"],
                                   datos["credential_stats"]["active"]))

    assert resultados == [("CONFIRMED", 2, 1), ("EXPIRED", 2, 0)]


@pytest.mark.asyncio
async def test_analitica_conserva_vencimientos_vacios_y_excluye_numero_positivo(tmp_path):
    autoridad, emisor, estudiante = (Wallet.generate() for _ in range(3))
    app = make_app(tmp_path, autoridad=autoridad, consensus="pow", peers=[])
    futuro = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
    casos = [(None, "CONFIRMED"), (0, "CONFIRMED"), (False, "CONFIRMED"), ([], "CONFIRMED"),
             ({}, "CONFIRMED"), (123, None), ("2000-01-02", "EXPIRED"), (futuro, "CONFIRMED")]

    transporte = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transporte, base_url="http://127.0.0.1") as cliente:
        registro = await cliente.post("/credentials/issuers",
                                      json={"issuer_address": emisor.address, "institution_code": "UPB"})
        assert registro.status_code == 200, registro.text
        assert (await cliente.post("/blocks/mine", json={})).status_code == 200
        credenciales = []
        for nonce, (vencimiento, estado) in enumerate(casos, 1):
            emision = create_credential_transaction(
                emisor.address, estudiante.address,
                {"student_name": "Estudiante de prueba", "degree": f"Diploma de prueba {nonce}",
                 "issue_date": "2000-01-01", "credential_type": "DEGREE", "program": "IA",
                 "expiry_date": vencimiento},
                emisor.private_key_hex, nonce=nonce,
            ).to_dict()
            admision = await cliente.post("/transactions", json=emision)
            assert admision.status_code == 200, admision.text
            credenciales.append((credential_id_of_tx(emision), estado))
        assert (await cliente.post("/blocks/mine", json={})).status_code == 200

        vigentes_por_ruta = []
        for ruta in ("/credentials/verify", "/public/credentials/verify"):
            vigentes = 0
            for id_credencial, estado in credenciales:
                verificacion = await cliente.get(f"{ruta}/{id_credencial}")
                if estado is None:
                    assert verificacion.status_code == 500
                    continue
                assert verificacion.status_code == 200, verificacion.text
                datos = verificacion.json()
                assert (datos["status"], datos["valid"]) == (estado, estado == "CONFIRMED")
                vigentes += datos["valid"]
            vigentes_por_ruta.append(vigentes)
        informe = await cliente.get("/ai/analytics")

    assert informe.status_code == 200, informe.text
    cifras = informe.json()["credential_stats"]
    assert (cifras["issued"], cifras["revoked"]) == (len(casos), 0)
    assert cifras["active"] == vigentes_por_ruta[0] == vigentes_por_ruta[1] == 6
