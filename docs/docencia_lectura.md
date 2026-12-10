# Verificador docente de solo lectura

El verificador lee una cadena PoW de práctica desde SQLite. El generador crea una
autoridad y un emisor ficticios, confirma dos emisiones en el mismo bloque y una
revocación en el siguiente. Conserva la base y la dirección pública de la
autoridad. Las llaves privadas se generan en memoria.

El servicio escucha en `127.0.0.1` y abre SQLite con `mode=ro`. Cada consulta
lee los bloques de la base. El veredicto reproduce los contratos y la prueba
Merkle se calcula con las transacciones confirmadas. El servicio admite
consultas de lectura y no inicia FastAPI, P2P ni un nodo de consenso.

## Preparar y abrir en la Pi 1

Ejecuta desde la raíz del proyecto y en una sesión de la Pi 1. Elige un
directorio nuevo y un puerto libre. El origen de los QR debe usar ese puerto.

```bash
datos_docencia="$PWD/data/docencia-lectura"
ss -ltn 'sport = :8082'
venv/bin/python -m scripts.preparar_docencia --salida "$datos_docencia" --origen http://127.0.0.1:8082
venv/bin/python -m scripts.servir_docencia --datos "$datos_docencia" --puerto 8082
```

En Windows, sustituye `venv/bin/python` por `venv\Scripts\python.exe`.
Abre `http://127.0.0.1:8082/` en el navegador de la misma Pi. Para probar el QR
en este perfil local, decodifícalo y abre el enlace en ese navegador. Un teléfono
que abra ese enlace intentará conectar a su propio loopback.

## Mantener el lector activo con systemd

Para una instalación persistente en la Pi 1, usa
[upbchain-docencia.service](../deploy/systemd/upbchain-docencia.service).
Instala una copia dedicada del lector en `/opt` desde el checkout de la versión
que vas a usar. La unidad carga el código desde ese directorio y no puede
acceder al directorio personal del operador. systemd asigna un usuario al
servicio y le concede solo el grupo de lectura de la práctica.

```bash
sudo install -d -o root -g root -m 0755 /opt/upbchain-docencia/scripts /opt/upbchain-docencia/security
sudo cp -R blockchain /opt/upbchain-docencia/
sudo install -o root -g root -m 0644 security/crypto_utils.py /opt/upbchain-docencia/security/
sudo install -o root -g root -m 0644 scripts/preparar_docencia.py scripts/servir_docencia.py /opt/upbchain-docencia/scripts/
sudo /usr/bin/python3 -m venv /opt/upbchain-docencia/venv
sudo /opt/upbchain-docencia/venv/bin/python -m pip install --require-hashes --only-binary=:all: -r requirements/rpi-bookworm-arm64-py311.txt
```

Para la primera instalación, copia únicamente `chain.db` y `docencia.json`
de la cadena que preparaste arriba. La instancia de systemd usa el puerto
`8082`. Detén antes cualquier lector manual que lo esté usando.

```bash
getent group upb-docencia >/dev/null || sudo groupadd --system upb-docencia
sudo install -d -o root -g upb-docencia -m 0750 /var/lib/upbchain-docencia
sudo install -o root -g upb-docencia -m 0640 "$datos_docencia/chain.db" "$datos_docencia/docencia.json" /var/lib/upbchain-docencia/
sudo install -o root -g root -m 0644 deploy/systemd/upbchain-docencia.service /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/upbchain-docencia.service
sudo systemctl daemon-reload
sudo systemctl enable --now upbchain-docencia.service
```

En el uso diario, abre **http://127.0.0.1:8082/** en el navegador de la Pi 1.
El servicio sigue activo al cerrar SSH y se inicia con la Pi. Para revisar
el estado o detener el servicio y su inicio automático:

```bash
systemctl status upbchain-docencia.service
sudo journalctl -u upbchain-docencia.service -n 30
sudo systemctl disable --now upbchain-docencia.service
```

Para volver a activarlo, usa `sudo systemctl enable --now upbchain-docencia.service`.
La base y sus metadatos quedan en el directorio de práctica al desactivar el servicio.

## Ejercicios

1. Copia el ID de la primera muestra en el formulario. La página indica
   **Válida en la práctica**. Abre el enlace del QR de la segunda muestra y
   comprueba **Revocada en la práctica**.
2. En cada página, copia el ID de la transacción de emisión y comprueba la
   rama Merkle y el trabajo del bloque.

   ```bash
   venv/bin/python scripts/verificar_prueba.py ID_DE_TRANSACCION --base-url http://127.0.0.1:8082
   ```

   La inclusión de la segunda emisión sigue siendo verificable después de su
   revocación. Compara la altura de emisión con el número de confirmaciones.

## Verificar el destino y repetir desde cero

Antes de los ejercicios, registra los puertos del nodo académico y del
verificador docente, sus directorios de datos, orígenes y la procedencia de las
llaves, sin copiar secretos. En la Pi, comprueba el puerto del verificador.
Desde otro equipo, confirma que no puede alcanzarlo. El proceso docente tiene
una sola escucha en loopback y no requiere acceso a la red académica.

```bash
ss -ltn 'sport = :8082'
origen_docencia=http://127.0.0.1:8082
curl -fsS "$origen_docencia/consensus"
curl -sS -o /dev/null -w '%{http_code}\n' "$origen_docencia/emisor"
curl -sS -o /dev/null -w '%{http_code}\n' "$origen_docencia/network"
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$origen_docencia/"
```

Se esperan el dominio `upb-lab-docencia:pow`, la altura de activación 2 y
los códigos `404`, `404` y `405`. Comprueba que el archivo de la cadena
docente conserva su suma SHA-256 después de las consultas.

```bash
sha256sum "$datos_docencia/chain.db"
```

Desde el origen administrativo autorizado, captura el estado académico antes
y después de los ejercicios y la restauración. En una ventana sin escrituras
académicas, deben coincidir altura, punta y conteo confirmado. Si hubo actividad
legítima, coteja la punta previa con el bloque a la misma altura al terminar.

```bash
curl -fsS "$origen_academico/stats" |
  jq '.chain | {height, last_block_hash, total_transactions}'
```

Detén el lector manual con Ctrl+C o la unidad con
`sudo systemctl stop upbchain-docencia.service`. Vuelve a preparar la cadena
en un directorio nuevo. Para el lector manual, abre ese directorio al arrancar.
Para systemd, guarda primero una copia del par anterior, instala los dos archivos
nuevos con los mismos permisos y arranca con
`sudo systemctl start upbchain-docencia.service`. Repite los ejercicios con sus
propios QR. Las llaves, IDs y hashes cambian. Los veredictos se reproducen.
Para conservar los mismos IDs, guarda conjuntamente `chain.db` y
`docencia.json` de la generación correspondiente.

Ejecuta la prueba local y adjunta al issue #44 su resultado, las dos corridas
y las comprobaciones del destino. La prueba automatizada usa una cadena
desechable y el servicio HTTP en loopback.

```bash
venv/bin/python -m pytest tests/test_docencia_lectura.py -q
```
