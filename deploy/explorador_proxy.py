"""Sirve el explorador del nodo mediante una lista de rutas de solo lectura."""

from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re


RUTAS = re.compile(
    r"/(?:static/(?:explorador\.html|upb-marca-blanca\.avif|verificador\.css|upb-simbolo\.avif)"
    r"|stats|blocks(?:\?size=20&order=desc|/\d+(?:/certificate)?)?"
    r"|tx/[a-f0-9]{64}/proof|verify(?:/[a-f0-9]{32}|\?id=[a-fA-F0-9]{32})?"
    r"|(?P<estado_publico>credentials/verify/[a-f0-9]{32}))"
)


class Explorador(BaseHTTPRequestHandler):
    def do_GET(self):
        ruta = "/verify" if self.path == "/" else self.path
        coincidencia = RUTAS.fullmatch(ruta)
        if not coincidencia:
            self.send_error(404)
            return

        origen = HTTPConnection("127.0.0.1", 8100, timeout=6)
        try:
            origen.request("GET", "/public" + ruta if coincidencia["estado_publico"] else ruta)
            respuesta = origen.getresponse()
            contenido = respuesta.read()
        except (OSError, HTTPException):
            self.send_error(502, "Nodo no disponible")
            return
        finally:
            origen.close()

        destino = None
        if 300 <= respuesta.status < 400 and respuesta.status != 304:
            prefijo = "/verify?id="
            if respuesta.status != 303 or not ruta.startswith(prefijo):
                self.send_error(502, "Redirección inesperada del nodo")
                return
            credencial = ruta.removeprefix(prefijo).lower()
            destino = f"/verify/{credencial}"
            if respuesta.getheader("Location") != destino:
                self.send_error(502, "Redirección inesperada del nodo")
                return

        self.send_response(respuesta.status)
        if destino is not None:
            self.send_header("Location", destino)
        self.send_header("Content-Type", respuesta.getheader("Content-Type", "application/octet-stream"))
        self.send_header("Content-Length", str(len(contenido)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(contenido)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8180), Explorador).serve_forever()
