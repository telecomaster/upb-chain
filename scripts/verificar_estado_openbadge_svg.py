"""Comprueba el Open Badge SVG descargado de la billetera con archivos locales."""

import argparse
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET


RAIZ_SVG = "{http://www.w3.org/2000/svg}svg"
CREDENCIAL_OB3 = "{https://purl.imsglobal.org/ob/v3p0}credential"
MAX_SVG_BYTES = 1024 * 1024


class ArbolSinDtd(ET.TreeBuilder):
    def doctype(self, nombre, identificador_publico, sistema):
        raise ValueError("El SVG no puede declarar un DTD")


def leer_jws(archivo: Path) -> str:
    """Extrae el único JWT de credencial del perfil SVG de UPB-Chain."""
    with archivo.open("rb") as entrada:
        contenido = entrada.read(MAX_SVG_BYTES + 1)
    if len(contenido) > MAX_SVG_BYTES:
        raise ValueError("El SVG supera el tamaño admitido")
    try:
        raiz = ET.fromstring(contenido, parser=ET.XMLParser(target=ArbolSinDtd()))
    except (ET.ParseError, LookupError) as error:
        raise ValueError(f"XML del SVG inválido: {error}") from error
    if raiz.tag != RAIZ_SVG:
        raise ValueError("El archivo no tiene una raíz SVG")
    credenciales = list(raiz.iter(CREDENCIAL_OB3))
    if len(credenciales) != 1 or credenciales[0] is not raiz.find(CREDENCIAL_OB3):
        raise ValueError("El SVG debe contener una sola credencial Open Badges como hija de la raíz")
    jws = credenciales[0].get("verify")
    if not jws:
        raise ValueError("La credencial SVG no contiene un JWS")
    return jws


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("diploma", type=Path, help="Open Badge SVG descargado de la billetera")
    ap.add_argument("lista", help="Lista de estado firmada en formato JWT")
    ap.add_argument("jwk", help="Llave pública JWK del emisor")
    ap.add_argument("perfil", help="URL de confianza del perfil del emisor")
    ap.add_argument("kid", help="URL de confianza de la llave pública")
    args = ap.parse_args(argv)
    try:
        jws = leer_jws(args.diploma)
        verificador = Path(__file__).with_name("verificar_estado_openbadge.mjs")
        try:
            resultado = subprocess.run(
                ["node", str(verificador), "-", args.lista, args.jwk, args.perfil, args.kid],
                input=jws.encode("utf-8"),
                check=False,
            )
        except FileNotFoundError as error:
            raise ValueError("No se encontró Node.js para comprobar la firma") from error
        if resultado.returncode in (0, 1, 2):
            return resultado.returncode
        raise ValueError("El verificador local no completó la comprobación")
    except (OSError, ValueError) as error:
        print(f"ESTADO SIN VERIFICAR. {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
