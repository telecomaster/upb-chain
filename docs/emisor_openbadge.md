# Publicar el emisor de diplomas Open Badges 3.0

El perfil identifica al emisor en un dominio HTTPS administrado o autorizado por la universidad.
El firmante conserva la llave RSA privada en su equipo y publica la JWK correspondiente con los
parámetros públicos `kty`, `n` y `e`. El nodo puede servir varias llaves públicas simultáneamente.

1. El responsable institucional aprueba el dominio, el nombre visible del perfil, la dirección
   del emisor en UPB-Chain y la llave RSA de al menos 2048 bits que usará el firmante.
2. En el nodo que servirá el perfil, se definen los tres campos en la configuración del proceso.
   Por ejemplo, en un entorno de pruebas:

   ```dotenv
   OPENBADGE_ISSUER_BASE_URL=https://credenciales.example
   OPENBADGE_ISSUER_NAME=Universidad de prueba
   OPENBADGE_PUBLIC_JWKS='{"rsa-01":{"kty":"RSA","n":"MODULO_BASE64URL","e":"AQAB"}}'
   ```

   Se sustituye `MODULO_BASE64URL` por el valor real exportado junto con `e`. Los identificadores
   usan letras ASCII, dígitos, guion o subrayado. La aplicación valida el origen HTTPS, el tipo
   y el tamaño de todas las llaves al arrancar. El perfil se habilita cuando se definen los tres
   campos. Los parámetros RSA privados provocan un error de configuración.
3. El proxy HTTPS del dominio institucional publica las rutas de la tabla desde un sitio
   Nginx dedicado. Copiar la [plantilla de Nginx](../deploy/nginx/emisor-openbadge.conf) al
   directorio de sitios incluido por Nginx. Ajustar las dos referencias a
   `credenciales.example`, las rutas del certificado y su llave TLS, y el archivo de lista.
   Usar el puerto real de la API de la red emisora. El puerto 8000 solo ilustra el
   formato de configuración. Usar loopback si Nginx y la API están en el mismo equipo,
   o la dirección privada del nodo si están en equipos distintos. El firewall mantiene
   los puertos de API y P2P en la red de confianza.

   Para diplomas emitidos en PBFT, apuntar a la API PBFT. Desde la LAN, comprobar en
   `GET /health` que `consensus` sea `pbft` y que `genesis_hash` coincida con el
   de la red emisora. Una instancia PoW independiente tiene su propia cadena. Repetir
   estas comprobaciones al ampliar de dos nodos físicos a cuatro o cambiar el destino
   del proxy.

   Ejecutar `nginx -t` antes de habilitar o recargar el sitio. La plantilla acepta
   `GET` y `HEAD` en las rutas publicadas. Las rutas de billetera, administración,
   historial de credenciales, métricas y datos quedan en la red de confianza. Los
   destinos externos reciben `Cache-Control: no-store` para consultar el estado actualizado.

   | Ruta pública | Contenido |
   | --- | --- |
   | `GET /emisores/upb` | Perfil JSON-LD con su identificador HTTPS y enlaces a las llaves. |
   | `GET /claves/rsa-01.jwk` | JWK pública identificada por la URL exacta del parámetro `--kid`. |
   | `GET /.well-known/jwks.json` | Conjunto de JWK públicas para comprobar la procedencia de la llave según la guía de 1EdTech. |
   | `GET /credentials/verify/{id}` | Proyección de estado para identificadores de 32 caracteres hexadecimales en minúscula. Nginx consulta `/public/credentials/verify/{id}` en la LAN y entrega `status`, `valid`, `pending_revocation` y `tx_id`. |
   | `GET /estado/revocacion.jwt` | Lista de revocación firmada, publicada como archivo estático con tipo `application/vc+jwt`. |

   La ruta de estado de la API local conserva su respuesta para los firmantes. Para
   la lista estática, publicar únicamente la salida JWT generada por
   `scripts.estado_openbadge` en el archivo indicado por `alias`. Se actualiza
   mediante reemplazo atómico y se mantiene vigente según las fechas de la lista.
   El registro SQLite de índices y la llave de firma permanecen en el equipo firmante.

4. El firmante usa el procedimiento de [emisión de diplomas Open Badges](credenciales_vc.md#entregar-un-diploma-open-badges-30-al-estudiante)
   con `--perfil https://credenciales.example/emisores/upb` y
   `--kid https://credenciales.example/claves/rsa-01.jwk`, sustituyendo el dominio de prueba y el
   identificador. Para la lista W3C, usar `--registro-estado` con el registro privado que
   corresponde a la URL de publicación. La modalidad histórica con `--base-publica` usa
   la consulta de estado individual. Comprobar desde fuera de la red local que el perfil, la JWK usada
   para firmar y la lista de revocación se descargan por HTTPS, que el estado devuelve
   solo los cuatro campos esperados y que las demás rutas dan `404`.

Para rotar la llave, se publica la nueva JWK con otro identificador y se empieza a firmar
con el nuevo `kid`. Se conserva la publicación de las llaves anteriores mientras se necesite
verificar diplomas emitidos con ellas. Reemplazar el material de un `kid` existente rompe las
firmas anteriores.

La aprobación del dominio y de la identidad del emisor pertenece a la universidad. La
certificación del producto requiere el proceso formal de 1EdTech.
[Guía de implementación de Open Badges 3.0](https://www.imsglobal.org/spec/ob/v3p0/impl/).
