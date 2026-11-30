"""Verificación local del diploma descargado desde la billetera estudiantil."""
import argparse
import json
from http.client import HTTPException
from pathlib import Path

from blockchain.contracts.credential import credential_id_of_tx
from blockchain.core.transaction import Transaction
from scripts.verificar_vc import fetch_http


def objeto_sin_duplicados(pares):
    """Rechaza títulos u otros campos con dos interpretaciones en el mismo JSON."""
    objeto = dict(pares)
    if len(objeto) != len(pares):
        raise ValueError("El diploma contiene claves duplicadas")
    return objeto


def verificar_diploma(datos, emisor, consultar=None):
    """Verifica la firma localmente y consulta solo el nodo elegido por el empleador."""
    if not isinstance(datos, dict):
        raise ValueError("Formato de diploma inválido")
    tx = Transaction.from_dict(datos)
    if tx.to_dict() != datos:
        raise ValueError("El diploma contiene campos adicionales o faltantes")
    ok, motivo = tx.is_consensus_valid()
    if not ok:
        raise ValueError(motivo)
    cid = credential_id_of_tx(datos)
    if cid is None or tx.sender != emisor:
        raise ValueError("Se requiere una emisión firmada por el emisor de confianza")

    estado = "DESCONOCIDO"
    if consultar:
        try:
            respuesta = consultar(f"/credentials/verify/{cid}")
        except (OSError, ValueError, HTTPException):
            respuesta = None
        if isinstance(respuesta, dict):
            actual = respuesta.get("status")
            if actual == "NOT_FOUND":
                estado = actual
            elif respuesta.get("tx_id") == tx.tx_id:
                if actual in ("REVOKED", "EXPIRED", "PENDING"):
                    estado = actual
                elif actual == "CONFIRMED" and respuesta.get("valid") is True:
                    estado = "REVOCACIÓN PENDIENTE" if respuesta.get("pending_revocation") else actual
    return {"firma": "VERIFICADA", "titulo": tx.payload["degree"], "estudiante": tx.recipient,
            "credencial": cid, "estado": estado}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("archivo", type=Path, help="Diploma JSON descargado de la billetera")
    ap.add_argument("--emisor", required=True, help="Dirección verificada por un canal institucional")
    ap.add_argument("--nodo", help="URL de un nodo de confianza para consultar el estado vigente")
    args = ap.parse_args(argv)
    try:
        datos = json.loads(args.archivo.read_text(encoding="utf-8"),
                           object_pairs_hook=objeto_sin_duplicados)
        resultado = verificar_diploma(datos, args.emisor, fetch_http(args.nodo) if args.nodo else None)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        print(f"Diploma rechazado: {exc}")
        return 1
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    if resultado["estado"] == "DESCONOCIDO":
        return 3
    return 0 if resultado["estado"] == "CONFIRMED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
