"""Comprueba un recibo OpenTimestamps contra una referencia Bitcoin local."""

import argparse
import json
from pathlib import Path

from blockchain.anchor_verification import cargar_referencia, verificar_ots
from blockchain.anchoring import MAX_PRUEBA_OTS


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("recibo", type=Path, help="Archivo .ots descargado del nodo")
    ap.add_argument("--digest", required=True, help="Hash hexadecimal del bloque UPB esperado")
    ap.add_argument("--referencia", type=Path, help="Archivo JSON de cabeceras Bitcoin de confianza")
    args = ap.parse_args(argv)
    try:
        with args.recibo.open("rb") as recibo:
            prueba = recibo.read(MAX_PRUEBA_OTS + 1)
        referencia = cargar_referencia(args.referencia) if args.referencia else {}
    except (OSError, ValueError) as exc:
        resultado = {"status": "unverifiable", "reason": str(exc)}
    else:
        resultado = verificar_ots(prueba, args.digest, referencia)
    print(json.dumps(resultado, ensure_ascii=False))
    return {"verified": 0, "pending": 3, "unverifiable": 1}[resultado["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
