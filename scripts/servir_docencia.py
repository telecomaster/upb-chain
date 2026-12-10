"""Sirve en loopback una cadena docente de SQLite con acceso de solo lectura."""

import argparse
from contextlib import closing
from html import escape
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit
from wsgiref.simple_server import make_server

import qrcode

from blockchain.contracts import default_contracts
from blockchain.contracts.accounts import AccountContract
from blockchain.contracts.credential import generate_credential_id
from blockchain.contracts.registry import ContractRegistry
from blockchain.core.block import Block, hash_meets_bits
from blockchain.core.merkle import MerkleTree, leaf_hash
from blockchain.core.transaction import TransactionType
from scripts.preparar_docencia import origen_docente


ID = r"[a-f0-9]{32}"
TX_ID = r"[a-f0-9]{64}"


def _pagina(titulo, contenido):
    return (f'<!doctype html><html lang="es"><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{titulo} · UPB-Chain Docencia</title>'
            f'<main><h1>{titulo}</h1><p>Ejercicio docente con datos ficticios. '
            f'Sin validez académica.</p>{contenido}</main></html>\n')


class Docencia:
    def __init__(self, datos):
        ruta = datos.resolve(strict=True)
        config = json.loads((ruta / "docencia.json").read_text(encoding="utf-8"))
        self.autoridad = config["autoridad"]
        self.origen = origen_docente(config["origen"])
        self.ubicacion = (ruta / "chain.db").as_uri() + "?mode=ro"
        self._cadena()

    def _cadena(self):
        with closing(sqlite3.connect(self.ubicacion, uri=True)) as base:
            bloques = [Block.from_dict(json.loads(data)) for data, in base.execute(
                "SELECT data FROM blocks ORDER BY height"
            )]

        if not bloques or bloques[0].hash != Block.create_genesis().hash:
            raise ValueError("La base docente no contiene el génesis esperado.")
        registro = bloques[1].transactions if len(bloques) > 1 else []
        if (len(registro) != 1 or registro[0]["type"] != TransactionType.ISSUER_REGISTER.value
                or registro[0]["sender"] != self.autoridad):
            raise ValueError("La base no corresponde a la autoridad docente.")
        for altura, bloque in enumerate(bloques[1:], 1):
            h = bloque.header
            if (h.index != altura or h.previous_hash != bloques[altura - 1].hash
                    or h.difficulty <= 0 or not hash_meets_bits(bloque.hash, h.difficulty)
                    or h.merkle_root != Block.compute_merkle_root(bloque.transactions)
                    or bloque.compute_hash() != bloque.hash):
                raise ValueError(f"Bloque docente inválido a la altura {altura}.")
        return bloques

    def _inicio(self, emisiones):
        tarjetas = []
        for cid, tx in emisiones.items():
            titulo = escape(tx["payload"]["degree"])
            tarjetas.append(
                f'<li><a href="/verify/{cid}">{titulo}</a><br><code>{cid}</code><br>'
                f'<img src="/qr/{cid}.png" width="180" height="180" alt="QR de {titulo}"></li>'
            )
        return _pagina("Verificador de docencia",
                       '<form action="/verify"><label for="credencial">ID de credencial</label> '
                       '<input id="credencial" name="id" required maxlength="32" '
                       'pattern="[0-9A-Fa-f]{32}"> <button>Consultar</button></form>'
                       '<p>Copia un ID o escanea su QR. Compara los dos veredictos y comprueba '
                       'la prueba de inclusión de una emisión.</p><ul>' + "".join(tarjetas) + "</ul>")

    def _detalle(self, cid, tx, bloques):
        registro = ContractRegistry([AccountContract(self.autoridad), *default_contracts(self.autoridad)])
        registro.rebuild(bloques)
        estado = registro.state("credentials").credential_status(cid, registro.height)
        etiqueta = {
            "CONFIRMED": "Válida en la práctica",
            "REVOKED": "Revocada en la práctica",
            "EXPIRED": "Expirada en la práctica",
        }[estado["status"]]
        tx_id = tx["tx_id"]
        altura = estado["block_index"]
        return _pagina(escape(tx["payload"]["degree"]),
                       f'<p>{etiqueta}</p><p>ID: <code>{cid}</code></p>'
                       f'<p>Transacción de emisión: <code>{tx_id}</code></p>'
                       f'<p>Bloque PoW: {altura}. Confirmaciones: {estado["confirmations"]}.</p>'
                       f'<p><a href="/tx/{tx_id}/proof">Prueba de '
                       f'inclusión</a> · <a href="/blocks/{altura}">Bloque de emisión</a> · '
                       '<a href="/">Consultar otro ID</a></p>')

    def _leer(self, ruta, consulta):
        if ruta == "/verify":
            cid = parse_qs(consulta).get("id", [""])[0].strip().lower()
            if re.fullmatch(ID, cid):
                return "303 See Other", "text/plain", "", [("Location", f"/verify/{cid}")]
            return "400 Bad Request", "text/plain", "Indica un ID válido.", []

        credencial = re.fullmatch(f"/verify/({ID})", ruta)
        qr = re.fullmatch(rf"/qr/({ID})\.png", ruta)
        prueba = re.fullmatch(f"/tx/({TX_ID})/proof", ruta)
        bloque = re.fullmatch(r"/blocks/(0|[1-9][0-9]{0,8})", ruta)
        if ruta == "/consensus":
            punta = self._cadena()[-1]
            return "200 OK", "application/json", json.dumps({
                "mode": "pow", "network": "upb-lab-docencia:pow", "transfer_activation_height": 2,
                "height": punta.header.index, "hash": punta.hash,
            }), []
        if ruta == "/" or credencial or qr or prueba or bloque:
            bloques = self._cadena()
            if bloque and (altura := int(bloque[1])) < len(bloques):
                return "200 OK", "application/json", json.dumps(bloques[altura].to_dict()), []
            emisiones = {
                generate_credential_id(tx["sender"], tx["recipient"], tx["payload"]): tx
                for b in bloques[1:] for tx in b.transactions
                if tx["type"] == TransactionType.CREDENTIAL_ISSUE.value
            }
            if ruta == "/":
                return "200 OK", "text/html", self._inicio(emisiones), []
            if credencial and credencial[1] in emisiones:
                cid = credencial[1]
                return "200 OK", "text/html", self._detalle(cid, emisiones[cid], bloques), []
            if qr and qr[1] in emisiones:
                imagen = BytesIO()
                qrcode.make(f"{self.origen}/verify/{qr[1]}").save(imagen, format="PNG")
                return "200 OK", "image/png", imagen.getvalue(), []
            if prueba:
                tx_id = prueba[1]
                for b in bloques[1:]:
                    for posicion, tx in enumerate(b.transactions):
                        if tx["tx_id"] == tx_id:
                            arbol = MerkleTree.from_leaves(leaf_hash(t) for t in b.transactions)
                            return "200 OK", "application/json", json.dumps({
                                "tx_id": tx_id, "block_index": b.header.index, "block_hash": b.hash,
                                "merkle_root": b.header.merkle_root, "leaf": arbol.leaves[posicion],
                                "proof": arbol.proof(posicion),
                            }), []
        return "404 Not Found", "text/plain", "Ruta o registro no encontrado.", []

    def __call__(self, entorno, responder):
        metodo = entorno["REQUEST_METHOD"]
        if metodo in ("GET", "HEAD"):
            try:
                estado, tipo, cuerpo, cabeceras = self._leer(entorno["PATH_INFO"], entorno["QUERY_STRING"])
            except (sqlite3.Error, ValueError, KeyError):
                estado, tipo, cuerpo, cabeceras = (
                    "503 Service Unavailable", "text/plain", "Cadena docente indisponible.", [],
                )
        else:
            estado, tipo, cuerpo, cabeceras = (
                "405 Method Not Allowed", "text/plain", "Consulta de solo lectura.", [("Allow", "GET, HEAD")],
            )
        if isinstance(cuerpo, str):
            cuerpo = cuerpo.encode("utf-8")
            if tipo.startswith("text/"):
                tipo += "; charset=utf-8"
        responder(estado, cabeceras + [
            ("Content-Type", tipo), ("Content-Length", str(len(cuerpo))),
            ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'none'; img-src 'self'; form-action 'self'; "
                                        "base-uri 'none'; frame-ancestors 'none'"),
        ])
        return [b"" if metodo == "HEAD" else cuerpo]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datos", type=Path, required=True, help="Directorio preparado para docencia.")
    parser.add_argument("--puerto", type=int, default=8082, help="Puerto de loopback.")
    args = parser.parse_args()
    aplicacion = Docencia(args.datos)
    if urlsplit(aplicacion.origen).port != args.puerto:
        parser.error("El puerto debe coincidir con el origen configurado en los QR.")
    with make_server("127.0.0.1", args.puerto, aplicacion) as servidor:
        print(f"Docencia en http://127.0.0.1:{servidor.server_port}/", flush=True)
        servidor.serve_forever()


if __name__ == "__main__":
    main()
