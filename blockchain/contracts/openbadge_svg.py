"""Empaqueta el JWS firmado como credencial SVG de Open Badges 3.0."""
from pathlib import Path
import os
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET


def ruta_svg(data_dir, tx_id):
    return Path(data_dir) / "openbadges" / f"{tx_id}.svg"


def publicar_svg(directorio, diploma, token):
    """Publica por emisión de forma atómica; una repetición idéntica conserva el archivo."""
    titulo = diploma["payload"]["degree"]
    svg = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg", "viewBox": "0 0 640 200",
                             "xmlns:openbadges": "https://purl.imsglobal.org/ob/v3p0"})
    ET.SubElement(svg, "title").text = titulo
    ET.SubElement(svg, "openbadges:credential", verify=token)
    ET.SubElement(svg, "rect", width="640", height="200", rx="12", fill="#122943")
    ET.SubElement(svg, "text", x="32", y="57", fill="#accbe8",
                  attrib={"font-family": "sans-serif", "font-size": "20"}).text = "Diploma académico"
    ET.SubElement(svg, "text", x="32", y="112", fill="white",
                  attrib={"font-family": "sans-serif", "font-size": "24"}).text = (
                      titulo if len(titulo) <= 38 else titulo[:37] + "…")
    ET.SubElement(svg, "text", x="32", y="164", fill="#accbe8",
                  attrib={"font-family": "sans-serif", "font-size": "17"}).text = diploma["payload"]["issue_date"]
    contenido = ET.tostring(svg, encoding="utf-8", xml_declaration=True)
    destino = directorio / f"{diploma['tx_id']}.svg"
    with NamedTemporaryFile(dir=directorio, delete=False) as temporal:
        nombre = Path(temporal.name)
    try:
        nombre.write_bytes(contenido)
        try:
            os.link(nombre, destino)
        except FileExistsError:
            if destino.read_bytes() != contenido:
                raise ValueError("Ya existe otro diploma firmado para esta emisión") from None
    finally:
        nombre.unlink(missing_ok=True)
    return destino
