# Despliegue en 2 Raspberry Pi 5 (4 réplicas PBFT, 2 por Pi)

Guía paso a paso (P1-10 y P0-7). Decisión de diseño (ROADMAP, P1-1): **4 réplicas PBFT, 2 por Pi, f = 1**.
Limitación aceptada: si se apaga un Pi caen 2 réplicas, quedan 2 < 2f+1 = 3 y PBFT **se detiene**
hasta que vuelva (ver [arquitectura](arquitectura.md) §4).

Cada comando de esta guía existe tal cual en los scripts (`--help` de cada uno lo confirma). Los
comandos de la **laptop** (Windows) van en PowerShell; los de las **Pi**, en bash.

## 0. Plano de la red

| Equipo | Réplica | API (HTTP) | P2P (mTLS) | Servicio systemd |
|---|---|---|---|---|
| Pi 1 (`IP1`) | `node_1` (primario de la vista 0) | 8000 | 8001 | `upbchain-node_1` |
| Pi 1 | `node_2` | 8010 | 8011 | `upbchain-node_2` |
| Pi 2 (`IP2`) | `node_3` | 8000 | 8001 | `upbchain-node_3` |
| Pi 2 | `node_4` | 8010 | 8011 | `upbchain-node_4` |

Reemplazar `IP1`/`IP2` por las IP fijas reales (reserva DHCP en el router, o IP estática). **La IP
queda escrita en los certificados y en la lista de réplicas**: si cambia, hay que repetir el paso 3.
`USUARIO` es el usuario Linux que se eligió al grabar el SD (en esta guía, `pi`).

Archivos en cada Pi (raíz del proyecto = `~/upb-chain`, nada de esto se versiona):

```
nodes/node_N.env          configuración de la réplica (incluye ADMIN_API_KEY, permisos 600)
keys/pbft_node_N.json     llave privada de firma PBFT de la réplica
keys/authority.json       llave de la autoridad UPB: SOLO en la Pi 1, para node_1 (opcional)
tls/ca.crt                certificado público de la CA
tls/node_N.crt / .key     certificado y llave de la réplica
pbft_replicas.json        lista pública de las 4 réplicas (idéntica en las dos Pi)
data/node_N/              chain.db de la réplica (se crea solo)
```

`ca.key` (la llave de la CA) **no sale de la laptop**.

## 1. Preparar cada Pi (en las dos)

Raspberry Pi OS 64-bit (Bookworm, Python 3.11). Con SSH ya habilitado:

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y git
sudo timedatectl set-ntp true
timedatectl status          # debe decir "System clock synchronized: yes" (si no, ver §9)
python3 --version           # 3.11.x
sudo hostnamectl set-hostname upb-pi1     # upb-pi2 en la otra: los informes de bench llevan el nombre
sudo sed -i "s/^127\.0\.1\.1.*/127.0.1.1\tupb-pi1/" /etc/hosts   # si no, cada sudo avisa "unable to resolve host"
```

## 2. Clonar el proyecto (en las dos)

```bash
git clone https://github.com/telecomaster/upb-chain.git ~/upb-chain
cd ~/upb-chain
git log --oneline -1        # anotar el commit: en las dos Pi debe ser el mismo (y el de la laptop)
```

Antes de clonar, comprobar en la laptop que todo lo que se va a desplegar ya está en
`origin/main` (`git status -sb` no debe decir `ahead`): las Pi clonan GitHub, no la laptop.

Si ya estaba clonado: `cd ~/upb-chain && git pull`. Las carpetas `nodes/`, `keys/`, `tls/`, `data/`
y el archivo `pbft_replicas.json` están en `.gitignore`: un `git pull` no los toca.

## 3. Generar llaves, CA y certificados (UNA vez, en la laptop)

Desde la raíz del repo en la laptop (necesita el venv con las dependencias):

```powershell
venv\Scripts\python.exe scripts\preparar_despliegue_rpi.py --ip-pi1 IP1 --ip-pi2 IP2 --usuario pi --autoridad-llave data\keys\authority.json
```

Qué hace (usa `crear_llave_replica`, `crear_ca` y `emitir_cert_nodo`; no duplica cripto):

- crea `data\despliegue\ca\ca.crt` y `ca.key`;
- crea las 4 llaves PBFT y **una** `pbft_replicas.json` con el orden `node_1..node_4`
  (direcciones `IP1:8001`, `IP1:8011`, `IP2:8001`, `IP2:8011`);
- emite un certificado por réplica (CN = `node_N`, SAN = la IP de su Pi);
- escribe los 4 `nodes/node_N.env` con una `ADMIN_API_KEY` aleatoria común (la imprime: **guardarla**)
  y el mismo `DID_WEB_DOMAIN` (por defecto `IP1:8000`; `--did-dominio upb.edu.bo` para el dominio
  real), así un VC exportado por cualquier réplica verifica contra cualquier otra;
- arma `data\despliegue\pi1\` y `data\despliegue\pi2\`, cada uno con la estructura de la raíz del
  proyecto y **solo** lo que esa Pi necesita. La llave de autoridad solo va al paquete de la Pi 1
  (`node_1`); sin `--autoridad-llave` las operaciones de emisores y `tokens/mint` darán 503.

`--autoridad-llave` debe ser la llave **original** de la autoridad, la que corresponde a
`GENESIS_AUTHORITY_ADDRESS` (`blockchain/core/block.py`, el génesis fijado). El script compara la
dirección de la llave con esa constante y **aborta** si no coincide; con otra llave la red
arrancaría con `tokens/mint` y los emisores devolviendo 503. No generar una llave nueva con
`crear_llave_autoridad.py` para una red existente (eso solo vale para una red nueva y obliga a que
todos los nodos borren su `DATA_DIR`). `verificar_red.py` (§6) también avisa si ningún nodo tiene
la llave cargada (`authority_key_loaded` en `/health`).

Opciones: `--dir-proyecto` (por defecto `/home/<usuario>/upb-chain`), `--salida`, `--api-base`,
`--p2p-base`, `--admin-key`. No sobrescribe: si `data\despliegue` ya existe y tiene contenido, se
niega (borrarlo a mano para empezar de cero).

Los `.env` generados dejan apagados el anclaje público y la IA federada. Para activarlos, agregar
a los 4 `nodes/node_N.env` (antes del paso 4, o después y reiniciar) `ANCHOR_INTERVAL=N` (necesita
internet; con `ANCHOR_ROLE=auto`, por defecto, ancla una sola réplica por bloque, rotando) y/o
`FEDERATED_AI=on`.

## 4. Copiar a cada Pi solo su paquete

```powershell
scp -r data\despliegue\pi1 USUARIO@IP1:~/paquete
scp -r data\despliegue\pi2 USUARIO@IP2:~/paquete
```

En **cada** Pi:

```bash
cp -r ~/paquete/. ~/upb-chain/ && rm -r ~/paquete
chmod 600 ~/upb-chain/keys/* ~/upb-chain/tls/*.key ~/upb-chain/nodes/*.env
ls ~/upb-chain/nodes ~/upb-chain/keys ~/upb-chain/tls
```

Comprobar que la Pi 1 tiene `node_1/node_2` y la Pi 2 `node_3/node_4`, y que **ninguna** tiene
`ca.key`.

## 5. Instalar y arrancar las réplicas (setup_rpi.sh, una vez por réplica)

`setup_rpi.sh` crea el venv, conserva el `nodes/node_N.env` que ya copiamos, crea la unidad
`upbchain-node_N` (usuario no root, `EnvironmentFile`, un solo worker), abre con ufw los puertos
de SSH y de la réplica, y espera hasta 60 s a que `/health` responda. `sudo` debe
ejecutarse desde la sesión del usuario normal (usa `SUDO_USER`; si no, `sudo UPB_USER=USUARIO bash ...`).

En Bookworm ARM64 con CPython 3.11 instala las versiones fijadas en
`requirements/rpi-bookworm-arm64-py311.txt` y exige hashes y ruedas binarias. Para actualizar solo
las dependencias de Python en ese entorno:

```bash
venv/bin/python -m pip install --require-hashes --only-binary=:all: -r requirements/rpi-bookworm-arm64-py311.txt
```

Las instalaciones en otras plataformas usan `requirements.txt`. Al modificar las dependencias
directas, regenere el archivo de Bookworm con `uv` desde la raíz del proyecto:

```bash
uv --no-config pip compile requirements.txt --default-index https://pypi.org/simple \
  --python-version 3.11 --python-platform aarch64-manylinux_2_36 --only-binary :all: \
  --generate-hashes --no-strip-extras --annotation-style line \
  -o requirements/rpi-bookworm-arm64-py311.txt
```

Verifique el archivo regenerado en un venv nuevo de Bookworm ARM64 para que pip compruebe
los hashes de todos los paquetes. Las dos réplicas de una misma Pi usan el mismo venv.

Pi 1:

```bash
cd ~/upb-chain
sudo bash scripts/setup_rpi.sh node_1 8000 8001
sudo SKIP_APT=1 bash scripts/setup_rpi.sh node_2 8010 8011
```

Pi 2:

```bash
cd ~/upb-chain
sudo bash scripts/setup_rpi.sh node_3 8000 8001
sudo SKIP_APT=1 bash scripts/setup_rpi.sh node_4 8010 8011
```

Orden de arranque: no importa. En PBFT cada réplica se conecta con las demás de
`pbft_replicas.json` y reintenta con espera creciente (hasta 60 s) mientras el otro Pi no esté. Lo
más cómodo: ejecutar primero la Pi 1 y después la Pi 2; en cuanto arranca la segunda, la red se
une sola. `PEERS` no hace falta. Los servicios arrancan solos al encender la Pi.

Estado y registros: `systemctl status upbchain-node_1`, `journalctl -u upbchain-node_1 -f`.

## 6. Verificar la red

Desde la laptop (las API están en la LAN; la llave no hace falta para esta lectura):

```powershell
venv\Scripts\python.exe scripts\verificar_red.py http://IP1:8000 http://IP1:8010 http://IP2:8000 http://IP2:8010 --espera 120
```

Debe terminar con `RED LISTA` y código de salida 0. Comprueba: `/health` de los 4; mismo hash de
génesis (y igual al del código local); mismo `CONSENSUS=pbft`; mismo `P2P_TLS=on`; alturas
convergentes; cada nodo con 3 pares activos; misma lista de réplicas (id, dirección, llave
pública), mismo n/f/quórum, cada URL es la réplica que dice ser, misma vista y primario; desfase de
reloj entre nodos < 2 s. También sirve desde una Pi (el script solo usa la biblioteca estándar):
`venv/bin/python scripts/verificar_red.py http://IP1:8000 ...`.

`PBFT: quórum alcanzable` puede salir `WARN` en una red recién arrancada y ociosa (todavía no hubo
mensajes PBFT). Para generar tráfico real, emitir una transacción en `node_1` (la que tiene la
llave de autoridad) y repetir la verificación:

```powershell
# en la laptop, desde la raíz del repo; KEY = la ADMIN_API_KEY que imprimió el paso 3.
# La dirección destino se genera localmente (no usar /wallet/generate por la LAN: devuelve la
# llave privada en claro); también sirve una dirección de la billetera del navegador (/billetera).
$DIR = venv\Scripts\python.exe -c "from blockchain.core.wallet import Wallet; print(Wallet.generate().address)"
$cuerpo = @{ recipient = $DIR; amount = 5 } | ConvertTo-Json -Compress
curl.exe -s -X POST http://IP1:8000/tokens/mint -H "X-API-Key: KEY" -H "Content-Type: application/json" -d $cuerpo.Replace('"','\"')
```

A los pocos segundos las 4 réplicas deben estar en altura 1 (`verificar_red.py` lo confirma) y cada
una debe tener 2f+1 réplicas activas. Esto prueba el camino completo (TX, PBFT con mTLS,
certificado de commit, persistencia). "Activa" = mensaje PBFT en los últimos 15 s
(3 x `PBFT_VIEW_TIMEOUT`): repetir `verificar_red.py` **enseguida** tras la TX; pasado ese plazo la
línea vuelve a `WARN` sin que nada esté mal.

Panel de cada réplica: `http://IP:PUERTO_API/` (dashboard) y `/consensus`. El panel, `/billetera`,
`/kiosco` y `/verify` funcionan sin internet (librerías incluidas en el repo); `/docs` (Swagger)
carga sus archivos de un CDN y sin internet queda en blanco.

## 7. Benchmark (P1-10)

El benchmark corre **en proceso, sin servidor ni puertos**, pero compite por CPU con las réplicas:
parar las de esa Pi mientras mide (con ambas Pi apagadas PBFT queda detenido; es esperado).

```bash
cd ~/upb-chain
sudo systemctl stop upbchain-node_1 upbchain-node_2        # Pi 2: node_3 y node_4
vcgencmd measure_temp; vcgencmd get_throttled              # antes (throttled=0x0 = sin estrangulamiento)
venv/bin/python scripts/bench_rpi.py --rapido --salida ~/bench_$(hostname)    # prueba de humo, segundos
nohup venv/bin/python scripts/bench_rpi.py --salida ~/bench_$(hostname) > ~/bench_$(hostname).log 2>&1 &
tail -f ~/bench_$(hostname).log      # termina con "Escrito: ...md" (la medición completa tarda minutos)
vcgencmd measure_temp; vcgencmd get_throttled              # después
sudo systemctl start upbchain-node_1 upbchain-node_2
```

Opciones de `bench_rpi.py`: `--rapido`, `--salida DIR`, `--consenso pow|pbft|ambos` (por defecto
ambos). Lo importante es que no haya réplicas corriendo en la Pi que se mide (las de la otra Pi no
influyen). El informe incluye `carga_1min`; debe ser baja (< 0,5) al empezar.

**Qué devolver** (de cada Pi, a la laptop con `scp USUARIO@IP:~/bench_*/*  .`):

1. `~/bench_<host>/bench_<host>_completo_<fecha>.md` y `.csv` (y los `rapido` si se quieren);
2. la salida de `vcgencmd measure_temp` y `vcgencmd get_throttled` antes y después;
3. la salida completa de `verificar_red.py` del paso 6;
4. si algo falló: `journalctl -u upbchain-node_N --no-pager -n 200 > ~/log_node_N.txt`.

Se copian a `docs/mediciones/` y se resumen en `docs/benchmark_hardware.md` (sin extrapolar: solo
lo medido en la Pi). Estos números no existen hasta que se ejecuten.

### Freno térmico del minero (opcional, idea 5)

Para que el minado PoW baje su ritmo cuando la Pi se calienta, agregar al `.env` del nodo
`THERMAL_THROTTLE=on` (umbrales `THERMAL_SOFT_C=70`, `THERMAL_HARD_C=80`, `THERMAL_MIN_DUTY=0.2`)
y reiniciar. Es local, no cambia la dificultad ni el consenso. Verificar con
`curl http://127.0.0.1:8000/health` (campo `thermal`). Para medir si ayuda (hipótesis, sin cifras
previas): `venv/bin/python scripts/bench_rpi.py --termico --termico-segundos 300` mina 300 s sin freno
y 300 s con freno y guarda la curva de temperatura y el hash rate en `docs/mediciones/`
(`--rapido` hace una corrida de 2 s de humo). Dejar enfriar la Pi entre corridas.

## 8. Operación diaria

| Acción | Comando (en la Pi) |
|---|---|
| Parar / arrancar una réplica | `sudo systemctl stop upbchain-node_1` / `start` |
| Reiniciar las 2 de una Pi | `sudo systemctl restart upbchain-node_1 upbchain-node_2` |
| Ver registros | `journalctl -u upbchain-node_1 -f` |
| Actualizar el código | `cd ~/upb-chain && git pull`, actualizar las dependencias como se indica en la sección 5 y reiniciar las réplicas |
| Cambiar un valor de `.env` | editar `nodes/node_N.env` y reiniciar esa réplica |

## 9. Solución de problemas

**Reloj / NTP.** Un reloj desviado rompe TLS (certificado "aún no válido"; los certificados nuevos
ya empiezan un día antes, así que solo un desfase de más de un día lo rompe) y los plazos de cambio
de vista de PBFT. Revisar `timedatectl status` en las dos Pi. Sin internet: `sudo timedatectl
set-ntp false && sudo timedatectl set-time "AAAA-MM-DD HH:MM:SS"` en ambas, y comprobar el desfase
con `verificar_red.py` (línea `reloj`).

**Un nodo caído sigue figurando como par activo.** El latido P2P (`P2P_PING_INTERVAL`, 3 s por defecto) consulta a cada par activo; si el proceso murió, el par se marca caído en ese plazo y se reconecta con backoff. Un par colgado o con el cable desconectado (sin RST) tarda `P2P_PING_MISSES` x (`P2P_PING_INTERVAL` + `P2P_PING_TIMEOUT`) en declararse caído (por defecto 2 timeouts de 3 s: unos 9 s). En una red muy cargada (PoW minando en las dos Pi) subir `P2P_PING_TIMEOUT` evita falsos positivos. Medido en portátil Windows con 4 réplicas PBFT y mTLS (no es una medida en Raspberry Pi): proceso muerto ~2,5 s (antes ~15 s; 2 s de ellos son el rechazo de conexión lento de Windows en loopback), dos muertos a la vez 4-6 s (se consultan en serie), proceso colgado 9,6-11 s. Mientras tanto las otras 3 réplicas siguen confirmando (~0,2 s por bloque en el ensayo).

**Una réplica con `chain.db` dañada o perdida (las demás bien).** No hace falta tocar las otras:
parar esa réplica, borrar solo su `data/node_N` y arrancarla; se resincroniza con certificados
desde las demás (ensayo en portátil: 3,4 s con 8 bloques).

```bash
sudo systemctl stop upbchain-node_2 && rm -rf ~/upb-chain/data/node_2 && sudo systemctl start upbchain-node_2
```

**TX pendientes tras un reinicio.** El mempool se guarda en `chain.db`: al arrancar se recarga y,
al reconectar, cada réplica reenvía sus TX pendientes a los pares (así llegan al primario).

**`verificar_red.py` da FAIL**

| Línea | Causa probable |
|---|---|
| `salud http://...` | servicio caído (`systemctl status`, `journalctl`), firewall (`sudo ufw status`), IP equivocada |
| `génesis` distinto | nodos con versiones distintas del código: `git log -1` en las dos Pi, `git pull`, reiniciar |
| `consenso` / `P2P TLS` distinto | `.env` mal copiado; todos deben tener `CONSENSUS=pbft` y `P2P_TLS=on` |
| `pares P2P` | TLS rechazado (CN del certificado, CA distinta, reloj), puerto P2P cerrado o IP de la lista de réplicas equivocada. Revisar `journalctl -u upbchain-node_N` en ambos extremos |
| `PBFT: conjunto de réplicas` | `pbft_replicas.json` distinto entre Pi: volver a copiar el de `data\despliegue` a las dos |
| `PBFT: réplica propia` | falta `PBFT_KEY_FILE` o `NODE_ID` no figura en la lista |
| `alturas` | una réplica sin sincronizar: esperar o reiniciarla; si persiste, ver la sección siguiente |

**Cambió una regla de consenso, o hay cadenas distintas / `chain.db` dañada.** Hay que borrar los
datos de **las 4 réplicas a la vez** (no las llaves ni los certificados: viven fuera de `data/`) y
volver a arrancar:

```bash
sudo systemctl stop upbchain-node_1 upbchain-node_2      # Pi 2: node_3 y node_4
rm -rf ~/upb-chain/data/node_1 ~/upb-chain/data/node_2   # Pi 2: node_3 y node_4
sudo systemctl start upbchain-node_1 upbchain-node_2
```

Si no se borran en las 4, la réplica con datos viejos rechaza o es rechazada (génesis o reglas
distintas).

**`Longitud de mensaje inválida: N` en el journal.** Un par mandó un marco mayor que el tope de
10 MB. Con la sincronización por lotes (P0-5) ningún nodo actualizado lo hace: casi siempre es una
réplica con código viejo (`git log -1` en las dos Pi). Se registra una sola línea por conexión, sin
traza. Esta versión cambia reglas de consenso (topes de tamaño, P0-3) y el protocolo de
sincronización: actualizar las 4 réplicas a la vez.

**Cambió la IP de una Pi.** La IP está en la lista de réplicas y en el certificado: repetir los
pasos 3 a 5 (borrar antes `data\despliegue` y los `data/node_*` de las 4 réplicas).

**Un Pi apagado.** PBFT se detiene (2 de 4 réplicas); no es un fallo: al volver a encender el Pi las
réplicas se reconectan solas y recuperan los bloques que faltan.

**`Address already in use`.** Otro proceso usa el puerto (¿se arrancó a mano un `uvicorn`?).
`sudo ss -ltnp | grep -E ':(8000|8001|8010|8011)'`.

**503 en emisores o `tokens/mint`.** La réplica no tiene `AUTHORITY_KEY_FILE` (solo `node_1`, y solo
si se pasó `--autoridad-llave`). Las demás réplicas lo devuelven por diseño.
Para registrar el primer emisor con la autoridad bajo custodia, se puede firmar
el alta sin conexión y enviar la transacción firmada a una réplica. Véase la
[guía del primer emisor](primer_emisor.md).

**Después de reiniciar la Pi no arranca nada.** `systemctl is-enabled upbchain-node_1` debe decir
`enabled`; si el servicio falla al arrancar antes de que haya red, `Restart=on-failure` lo reintenta
cada 5 s.

## 10. Simulación en una sola máquina

Para ensayar la guía sin las Pi (los mismos archivos `.env`, TLS activado, 4 procesos `uvicorn` en
loopback), generar los paquetes con `--ip-pi1 127.0.0.1 --ip-pi2 127.0.0.1 --api-base 9300
--p2p-base 9301 --desfase-pi2 40 --dir-proyecto <carpeta>`, copiar `pi1` y `pi2` a `<carpeta>` y
lanzar cada réplica con `uvicorn api.app:app --port <API_PORT>` y las variables de su `.env`.
`uvicorn` debe correr desde la raíz del repo (las rutas relativas y el import `api.app` dependen de
ello). En PowerShell, para arrancar un nodo desde su archivo de entorno:

```powershell
# desde la raíz del repo; ajustar el archivo y el puerto API de la réplica
Get-Content <carpeta>\nodes\node_1.env | Where-Object { $_ -match '^\s*[^#\s][^=]*=' } | ForEach-Object {
    $k, $v = $_ -split '=', 2
    Set-Item -Path "Env:$($k.Trim())" -Value $v.Trim()
}
venv\Scripts\python.exe -m uvicorn api.app:app --host 127.0.0.1 --port 9300
```

**Una ventana de PowerShell nueva por réplica**: el fragmento deja las variables en la sesión, y
una variable que solo está en `node_1.env` (p. ej. `AUTHORITY_KEY_FILE`) pasaría a `node_2` si se
arranca desde la misma ventana. Además, en la laptop `AUTHORITY_KEY_FILE` vale por defecto
`data/keys/authority.json`: si ese archivo existe en el repo, todas las réplicas simuladas cargan la
llave (en las Pi no pasa: el paquete la deja en `keys/authority.json` y solo `node_1` la apunta).

Así se validó la guía antes del despliegue (4 réplicas, mTLS, un bloque confirmado,
`verificar_red.py` en verde). Ensayo completo del 2026-11-27 (portátil Windows, no Pi): red lista
~5 s después de lanzar los 4 procesos; commit visible en las 4 en ~0,2 s; credencial firmada en el
navegador y VC verificada con `verificar_vc.py` desde otra réplica; réplica muerta, colgada,
"Pi 1" apagada (2 réplicas) y réplica borrada: todas se recuperan solas.
## Superficies web

En el nodo académico, usar `WEB_PROFILE=academica` y mantener FastAPI en loopback.
El espacio emisor está en `/emisor` y la billetera en `/billetera`. El espacio emisor
requiere una conexión local y firma con la billetera del emisor en el navegador.

Para publicar el verificador, seguir el [procedimiento de activación](#activar-el-verificador-público).
El sitio de Open Badges mantiene su [configuración propia](emisor_openbadge.md).

En la red docente independiente, usar `WEB_PROFILE=laboratorio`, con su propio
`DATA_DIR`, configuración P2P y datos de práctica. La raíz abre `/laboratorio`,
y `/laboratorio/panel` conserva la telemetría y los ejercicios de la red docente.

### Activar el verificador público

1. Confirmar con la UPB el dominio, el responsable de DNS y de la renovación del
   certificado, y la réplica académica que atenderá las consultas. Identificar los
   orígenes grabados en QR ya entregados y acordar cómo conservar su acceso. Guardar
   la configuración vigente de Nginx, los registros DNS que se cambiarán y los valores
   actuales de `VERIFIER_BASE_URL` de cada réplica.
2. Adaptar la [plantilla de Nginx](../deploy/nginx/verificador.conf) para el dominio
   aprobado. Si Nginx termina HTTPS, configurar `listen 443 ssl`, `server_name`, la
   cadena del certificado y su llave. Si HTTPS termina en un proxy institucional,
   configurar allí el certificado y mantener privada la escucha del verificador.
   Apuntar las rutas al puerto interno de la réplica académica y mantener FastAPI en
   loopback. Conservar la lista de rutas de la plantilla, el límite a `GET` y `HEAD`
   y `Cache-Control: no-store`.
3. Ejecutar `sudo nginx -t` y, si pasa, `sudo systemctl reload nginx`. En el punto
   que termina HTTPS, comprobar el sitio con el nombre aprobado antes de dirigirle el
   DNS público. Tras aplicar el cambio de DNS, realizar las comprobaciones de abajo
   desde fuera de la LAN antes de generar QR nuevos con ese origen.
4. Fijar `VERIFIER_BASE_URL=https://DOMINIO_APROBADO` en cada `nodes/node_N.env`.
   Reiniciar una réplica por vez con `sudo systemctl restart upbchain-node_N`.
   Comprobar su `/health` y el retorno de sus pares antes de pasar a la siguiente.
   Los enlaces de interoperabilidad siguen configurados con `PUBLIC_BASE_URL` y
   `DID_WEB_DOMAIN`. Generar un QR de prueba tras el cambio y escanearlo desde fuera
   de la LAN.

#### Comprobación desde fuera de la LAN

- Abrir el dominio aprobado con un navegador usando una conexión externa. Comprobar
  que HTTPS valida la cadena y el nombre del certificado. Introducir el ID de un diploma
  de prueba autorizado en `/verify` y comprobar que la consulta redirige a `/verify/ID`.
  El QR nuevo debe abrir la misma página. Verificar el veredicto y comprobar que la
  página omite el nombre y la nota del titular.
- Consultar `GET /credentials/verify/ID`. Debe devolver solo `status`, `valid`,
  `pending_revocation` y `tx_id` con `Cache-Control: no-store`. Desde la raíz del
  repositorio y con el entorno virtual activo, comprobar el diploma descargado con
  la dirección del emisor obtenida por un canal institucional.

  ```bash
  python -m scripts.verificar_diploma diploma.json --emisor DIRECCION_EMISOR --nodo https://DOMINIO_APROBADO
  ```

  La CLI muestra `VERIFICADA` en `firma` y `CONFIRMED` en `estado` para un diploma
  vigente, con código de salida 0. Si se usa un diploma de prueba autorizado ya
  revocado, el estado esperado es `REVOKED` y el código de salida es 1.
- Comprobar que `/emisor`, `/billetera`, `/laboratorio`, `/kiosco`, `/docs` y
  `/health` responden 404 en el dominio público. Un `POST` a `/verify` debe
  responder 405. La salud de las réplicas se comprueba por la red interna.

#### QR entregados y reversión

El QR conserva el origen que llevaba cuando se generó. Probar una muestra de cada
origen anterior. Si ese origen sigue bajo control institucional, mantener allí el
verificador o redirigir las rutas de verificación al destino acordado conservando el
ID. Si un QR apunta a un origen interno o retirado que el destinatario no puede
alcanzar, volver a generar y entregar el QR.

Si falla HTTPS, la verificación del diploma o el aislamiento de rutas, restablecer el
sitio anterior. Restaurar los registros DNS modificados y la configuración de Nginx.
Ejecutar `sudo nginx -t` antes de recargar. Si ya se cambió `VERIFIER_BASE_URL`,
restaurar los valores anteriores y reiniciar las réplicas una por vez. Volver a
verificar desde fuera de la LAN y revisar la salud de las réplicas por la red interna.
Si se entregaron QR durante el corte, mantener accesible también ese origen aprobado
o reemplazar esos QR.

### Explorador interno

Sirve el explorador desde `http://127.0.0.1:8180/static/explorador.html` y usa la
réplica académica PBFT en `127.0.0.1:8100`. Mantenerlo en loopback. Para consultarlo
desde la laptop, usar la URL privada de Tailscale Serve si ya está configurada o abrir un túnel SSH con `ssh -L 8180:127.0.0.1:8180 USUARIO@IP_PI`.
El verificador público conserva su propio origen.

Desde una copia local de confianza en la Pi, identificar el hash completo del commit de la
réplica que sirve la página y los recursos estáticos. Instalar el proxy y la unidad
systemd de ese mismo commit. El instalador lee los archivos de Git y registra el hash
tras arrancar el servicio.

```bash
sudo python3 scripts/instalar_explorador.py "$REVISION"
systemctl is-active upbchain-explorador.service
curl -fsS http://127.0.0.1:8180/static/explorador.html >/dev/null
curl -fsS http://127.0.0.1:8180/stats
curl -sS -D - -o /dev/null "http://127.0.0.1:8180/verify?id=$ID_CREDENCIAL"
```

La última consulta debe devolver `303` y la ruta `/verify/<id>` en `Location`.
Abrir la página por el acceso privado y comprobar que aparecen los bloques y se abre el detalle.
Si el nodo responde en otro puerto o el perfil web de la réplica no sirve los recursos
del explorador, corregir el despliegue antes de habilitar el acceso.

Antes de actualizar, conservar la revisión que pasó estas comprobaciones
(`cat /usr/local/lib/upbchain/explorador-revision`). Repetir la instalación con el hash
anterior para revertir el proxy y la unidad, y repetir las comprobaciones. Mantener
alineada la revisión de los recursos que sirve la réplica. La reversión del explorador
no requiere restaurar datos de la cadena ni reiniciar las otras réplicas.
