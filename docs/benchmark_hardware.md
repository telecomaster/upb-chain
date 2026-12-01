# Benchmark de hardware (P1-10)

El 2026-12-01 se midió la confirmación PBFT entre dos Raspberry Pi 5 en LAN.
Las mediciones en proceso del 2026-11-30 se describen más abajo.

## Confirmación PBFT en LAN con y sin consultas de analítica (#4)

Se preparó una red desechable por fase con cuatro réplicas y mTLS, dos réplicas por equipo.
Los servidores ejecutaron la revisión `6a5052a`. El cliente programó 32 votos sintéticos por fase,
uno cada dos segundos (0,5 votos/s), con sondeo cada 0,5 s y hasta 10 s de drenaje.
Primero se midió la red sin consultas. En la segunda fase el cliente lanzó dos consultas de
analítica por turno cuando habían terminado las anteriores.

| Fase | Duración efectiva (s) | Votos certificados / programados | Mediana (ms) | p95 (ms) | Lecturas HTTP totales | Analítica HTTP 200 / 503 |
|---|---:|---:|---:|---:|---:|---:|
| Sin analítica | 63,931 | 32 / 32 | 953,974 | 1672,540 | 713 | 0 / 0 |
| Con analítica | 62,677 | 32 / 32 | 866,987 | 1484,444 | 821 | 50 / 14 |

La latencia se cuenta desde el envío del voto hasta la recepción de su prueba de inclusión
en las cuatro réplicas. Para incluir el voto en los percentiles se exigió además un certificado
PBFT válido. Se admitieron y certificaron todos los votos. Con 32 observaciones, el p95
corresponde al valor en la posición 31 al ordenar las latencias de menor a mayor.

Se midió una sola pareja de fases en orden fijo y con una sola tasa de llegada. El menor p95
observado en la segunda fase no permite atribuir una mejora a la analítica ni estimar la
capacidad máxima de la red. Los servicios académicos respondieron en las comprobaciones
realizadas antes, durante y después del ensayo.

## Carrera de consensos en loopback sobre Raspberry Pi 5 (#9)

El 2026-12-01 se ejecutó una vez en cada equipo el arnés de la revisión `5cef9c7`,
primero en PoW a 14 bits y después en PBFT. Se ofrecieron 40 transacciones `DATA_RECORD`
por fase con llegadas de Poisson de media 10 TX/s y semilla 7. Para repetir el ensayo,
ejecute el siguiente comando con el entorno virtual activo.

```bash
python scripts/experiments/carrera_consensos.py --tx 40 --tasa 10 --semilla 7 --bits 14 --salida resultados-carrera
```

| Equipo | Consenso | Confirmadas / enviadas | Mediana (ms) | p95 (ms) | TX/s | CPU (s) | Punta final común |
|---|---|---:|---:|---:|---:|---:|---|
| A | PoW | 40 / 40 | 876,5 | 4438,4 | 5,65 | 7,80 | Sí |
| A | PBFT | 40 / 40 | 63,3 | 108,3 | 12,81 | 2,20 | Sí |
| B | PoW | 40 / 40 | 443,1 | 1528,5 | 8,69 | 5,44 | Sí |
| B | PBFT | 40 / 40 | 78,5 | 118,4 | 12,79 | 2,18 | Sí |

Al detener los mineros del equipo A quedaron puntas PoW distintas. El arnés minó un bloque
de cierre fuera de la medición y comprobó la convergencia. En el equipo B bastó la
sincronización final.

En cada fase, cuatro nodos comparten un proceso de Python en un solo equipo y se comunican
por sockets de loopback. Cada nodo usa su propia base de datos temporal. La semilla fija los
tamaños de los registros sintéticos, los intervalos entre envíos y el nodo de entrada.
Las llaves y las firmas se generan de nuevo en cada fase.

La latencia comienza tras admitir la transacción en el nodo de entrada y termina cuando
el observador encuentra la transacción en las cuatro cadenas. En PoW se observa la primera
inclusión, reversible ante una reorganización. En PBFT la inclusión requiere un certificado
de commit. El p95 usa el rango más cercano. Los TX/s relacionan las transacciones observadas
con el tiempo desde el primer envío hasta la última confirmación. La CPU se expresa en
segundos de proceso acumulados por los cuatro nodos. Estos resultados describen una corrida
por equipo con esta secuencia de llegadas. Estimar la capacidad máxima o la latencia entre
equipos requiere otro diseño experimental.

## Qué se mide y cómo

`scripts/bench_rpi.py` usa el mismo código que el nodo, sin servidor, sin puertos y con un
`DATA_DIR` temporal (nunca toca `data/`):

| Medida | Cómo |
|---|---|
| Hash rate | hashes/s de `Block.compute_hash` (SHA-256 sobre el JSON del bloque), por lotes durante unos segundos |
| Curva dificultad/tiempo | minado real con `ProofOfWork.mine` de varios bloques por cada dificultad en **bits** (objetivo `2**(256-bits)`); tiempo medio/máximo e intentos medios frente a los esperados (`2**bits`) |
| Temperatura | `vcgencmd measure_temp`; si no existe, `/sys/class/thermal/thermal_zone0/temp`; si no, "no disponible". Se lee antes y después de la carga |
| RAM | `/proc/meminfo` (total y disponible) y `/proc/self/status` (RSS y pico del proceso); solo biblioteca estándar, sin `psutil` |
| TPS | en proceso y en un solo nodo: construir y firmar, admitir al mempool (firma + contratos) y minar, validar y aplicar bloques de hasta 50 TX `TOKEN_TRANSFER`; se reporta cada fase y el total |
| TPS con PBFT | 4 réplicas en proceso (f=1, red en memoria, sin sockets), `TOKEN_TRANSFER` firmadas en bloques de hasta 50 TX con certificado de commit (2f+1 firmas); fases firma / admisión al mempool de las 4 réplicas / consenso, y latencia de commit por bloque (mediana y p95) |

Cada informe lleva el equipo (anfitrión, plataforma, CPU, núcleos, Python, fecha UTC): ninguna cifra
se debe citar sin él.

Alcance y límites:

- El TPS de PoW es de **un nodo** con dificultad de minado baja (4 bits), de modo que
  refleja firma ECDSA, validación y SQLite, no el minado. No incluye red P2P.
- El TPS de PBFT usa 4 réplicas en un solo intérprete con red en memoria (entrega síncrona): mide
  el coste de CPU del protocolo (firmas de los mensajes, certificado, validación y SQLite en cada
  réplica), no la latencia de una red real ni de una LAN entre Pi. La latencia comparada PoW/PBFT
  con P2P real por loopback está en `scripts/experiments/carrera_consensos.py`.
- La latencia de commit de un bloque es el tiempo hasta que las 4 réplicas lo tienen en su cadena.
- La temperatura bajo carga sostenida y el estrangulamiento térmico requieren una corrida larga en
  la Pi; este script toma solo dos lecturas (antes/después).

## Cómo ejecutarlo en la Raspberry Pi

```bash
git pull && venv/bin/python -m pip install -r requirements.txt   # o uv pip install
venv/bin/python scripts/bench_rpi.py --rapido      # prueba de humo (segundos)
venv/bin/python scripts/bench_rpi.py               # medición completa (hasta 18 bits), PoW y PBFT
venv/bin/python scripts/bench_rpi.py --consenso pbft   # solo PBFT (opciones: pow | pbft | ambos)
```

Los resultados se escriben en `docs/mediciones/bench_<anfitrion>_<perfil>_<fecha>.md` y `.csv`
(cambie el directorio con `--salida`). Recomendaciones: sin otros procesos pesados, con el nodo
detenido, ventilación/disipador en su estado habitual, y repetir la corrida completa 3 veces.
Ejecutarlo en cada Pi y copiar las tablas de abajo (o enviar los `.md`/`.csv`).

### Semilla de 50+ bloques

```bash
venv/bin/python scripts/semilla_bloques.py --data-dir /ruta/a/semilla --bloques 55 --bits 2
```

Crea una cadena con un emisor registrado, credenciales, `TOKEN_MINT` y `TOKEN_TRANSFER`, firmadas
con las reglas reales (nonce = confirmado + 1). Si existe la llave de autoridad del génesis
(`data/keys/authority.json`) se usa; si no, se genera una autoridad local en
`<data-dir>/keys/` y la cadena solo valida en nodos construidos con esa dirección (útil para
bancos de medición, no para unirse a la red). La dificultad inicial es regla de consenso: el nodo
que lea la cadena debe arrancar con `MINING_DIFFICULTY` igual a `--bits`. El script exige
`--data-dir` y nunca escribe en `data/` por su cuenta.

## Cobertura de pruebas

`pytest-cov` está en `requirements.txt` y la configuración en `.coveragerc` (excluye `venv`,
`tests`, `scripts` y `contratos_estudiantes`):

```bash
venv\Scripts\python.exe -m pytest tests -q --cov
```

El 2026-11-30 se ejecutó la suite completa sobre una copia temporal del commit `153a3e4`
en el equipo A con Python 3.11.2. Pasaron 823 pruebas, con un fallo esperado y una advertencia.
La cobertura total fue **92,20 %** sobre 8537 sentencias, con 666 sin ejecutar.

Medido en el portátil de desarrollo (2026-11-25, 456 pruebas): **90 % de cobertura total**
(6068 sentencias). Módulos por debajo de 80 %: `blockchain/consensus/proof_of_work.py` (66 %),
`security/monitor.py` (70 %) y `security/attacks/eclipse.py` (74 %).

## Resultados controlados en Raspberry Pi 5

El 2026-11-30 se hicieron tres corridas completas en cada equipo, con los servicios del nodo
detenidos durante cada ventana y restaurados después. Ambos son Raspberry Pi 5 Model B Rev 1.1,
4 núcleos, Linux 6.12.115 aarch64 y Python 3.11.2. Las corridas comenzaron entre 20:37:02 y
20:37:39 UTC en A y entre 20:37:00 y 20:37:36 UTC en B. La carga de un minuto al inicio fue
0,00, 0,28 y 0,44 en cada equipo. `vcgencmd get_throttled` devolvió `0x0` antes y después de
cada corrida: no se registraron banderas activas ni históricas en esas lecturas. La ventilación
no está documentada. Las mediciones completas anonimizadas están en
[rpi5_controlado_2026-11-30.csv](mediciones/rpi5_controlado_2026-11-30.csv).

Cada valor es la mediana de tres corridas, calculada por medida. Cada corrida usa 500 TX en
10 bloques por consenso, PoW a 4 bits y PBFT con cuatro réplicas en memoria.

| Medida | Equipo A | Equipo B |
|---|---:|---:|
| Hash rate (H/s) | 109698 | 109808 |
| PoW total (TX/s) | 199,0 | 200,1 |
| PoW firma / admisión / bloques (TX/s) | 418,5 / 875,5 / 669,3 | 418,3 / 880,7 / 688,2 |
| PBFT total (TX/s) | 59,0 | 59,0 |
| PBFT firma / admisión / consenso (TX/s) | 418,6 / 214,5 / 100,7 | 418,6 / 218,0 / 100,4 |
| Commit PBFT: mediana / p95 por corrida (ms) | 454,1 / 774,3 | 460,8 / 754,7 |
| Temperatura inicial / final (°C) | 62,0 / 62,6 | 60,4 / 60,9 |
| RAM total / pico del proceso (MiB) | 16215,0 / 40,3 | 16219,0 / 40,2 |

El p95 mostrado es la mediana de tres p95, cada uno calculado sobre diez bloques; no es el
p95 conjunto. La temperatura es puntual y no caracteriza carga sostenida. El ensayo no mide
latencia ni TPS de una LAN: PBFT usa red en memoria y PoW un solo nodo. Tres corridas no
establecen intervalos de confianza.

Curva: mediana de los tiempos medios de tres corridas de cinco bloques por punto. Los intentos
son deterministas y se repiten entre corridas; no son quince muestras independientes.

| Bits | Tiempo medio A (s) | Tiempo medio B (s) | Intentos medios | Intentos esperados |
|---:|---:|---:|---:|---:|
| 8 | 0,0007 | 0,0007 | 406 | 256 |
| 12 | 0,0040 | 0,0041 | 2502 | 4096 |
| 14 | 0,0337 | 0,0342 | 21091 | 16384 |
| 16 | 0,0992 | 0,1008 | 62153 | 65536 |
| 18 | 0,4835 | 0,4863 | 303562 | 262144 |

## Referencia previa en Raspberry Pi 5

Se resumen seis CSV de perfil completo, tres corridas por equipo, del 2026-11-30.
Las observaciones por corrida están en el [CSV de mediciones](mediciones/rpi5_2026-11-30.csv).
Ambos equipos
son Raspberry Pi 5 Model B Rev 1.1, 4 núcleos, Linux 6.12.115 aarch64 y Python 3.11.2.
Las corridas del equipo A comenzaron entre 19:18:21 y 19:18:59 UTC y las del equipo B entre
19:55:29 y 19:56:11 UTC. La carga de un minuto registrada al inicio varió entre 1,20 y 1,37
(A) y entre 0,53 y 1,29 (B). No consta que los servicios estuvieran detenidos ni el estado de
ventilación, por lo que no se asume un entorno aislado.

Cada celda numérica es la mediana de las tres cifras registradas para esa medida; las medianas
por fase se calculan independientemente. El perfil usa 500 TX en 10 bloques por consenso, PoW
con 4 bits y PBFT con cuatro réplicas en memoria.

| Medida | Equipo A | Equipo B |
|---|---:|---:|
| Hash rate (H/s) | 111459 | 109316 |
| PoW total (TX/s) | 200,0 | 201,0 |
| PoW firma / admisión / bloques (TX/s) | 417,7 / 873,5 / 693,7 | 418,7 / 881,6 / 686,2 |
| PBFT total (TX/s) | 59,2 | 59,5 |
| PBFT firma / admisión / consenso (TX/s) | 418,4 / 217,8 / 100,7 | 418,8 / 217,9 / 101,5 |
| Commit PBFT: mediana / p95 por corrida (ms) | 456,4 / 751,4 | 454,3 / 733,3 |
| Temperatura inicial / final (°C) | 62,6 / 62,6 | 63,1 / 62,6 |
| RAM total / pico del proceso (MiB) | 16215,0 / 38,4 | 16219,0 / 38,4 |

La fila de latencia es la mediana de las medianas y la mediana de los p95 de cada corrida;
no es un percentil calculado sobre todas las observaciones. Los p95 por corrida variaron entre
728,8 y 1675,3 ms en A y entre 731,5 y 2075,0 ms en B, con solo diez bloques por corrida.
Las temperaturas son lecturas puntuales, no máximos ni prueba de carga térmica sostenida.

Curva de dificultad: mediana de los tiempos medios de tres corridas, con cinco bloques por punto.
Los intentos corresponden a las entradas deterministas del ensayo, repetidas entre corridas;
no son quince muestras independientes de dificultad.

| Bits | Tiempo medio A (s) | Tiempo medio B (s) | Intentos medios observados | Intentos esperados |
|---:|---:|---:|---:|---:|
| 8 | 0,0008 | 0,0008 | 406 | 256 |
| 12 | 0,0042 | 0,0043 | 2502 | 4096 |
| 14 | 0,0336 | 0,0345 | 21091 | 16384 |
| 16 | 0,0990 | 0,1013 | 62153 | 65536 |
| 18 | 0,4780 | 0,4946 | 303562 | 262144 |

El hash rate mide `Block.compute_hash`, mientras la curva mide el minero; no son tasas
intercambiables. Las cifras no caracterizan la latencia ni el rendimiento de PBFT entre equipos,
y tres corridas no bastan para establecer intervalos de confianza o rendimiento sostenido.

## Referencia: portátil de desarrollo (NO es una Raspberry Pi)

Salida real de `scripts/bench_rpi.py` (perfil completo) el 2026-11-25 en un portátil/equipo de
escritorio de desarrollo: Windows 11, AMD64 (AuthenticAMD Family 23), 12 núcleos, Python 3.12.6,
16 GiB de RAM. Solo sirve para comprobar que el script funciona y para comparar órdenes de magnitud
en el futuro; **no** representa a la Pi. La temperatura no está disponible en este equipo.

| Hashes | Segundos | Hashes/s |
|---:|---:|---:|
| 292000 | 3.014 | 96877 |

| Bits | Bloques | Tiempo medio (s) | Tiempo máx. (s) | Intentos medios | Intentos esperados |
|---:|---:|---:|---:|---:|---:|
| 8 | 5 | 0.0047 | 0.01 | 406 | 256 |
| 12 | 5 | 0.0282 | 0.0526 | 2502 | 4096 |
| 14 | 5 | 0.2412 | 0.5094 | 21091 | 16384 |
| 16 | 5 | 0.7001 | 2.0474 | 62153 | 65536 |
| 18 | 5 | 3.425 | 6.66 | 303562 | 262144 |

Con solo 5 bloques por punto los tiempos son muy variables (distribución geométrica): por eso se
reportan también los intentos medios frente a `2**bits`.

| Fase del TPS (500 TX en 10 bloques, 4 bits) | Segundos | TX/s |
|---|---:|---:|
| Construir y firmar | 0.911 | 549.1 |
| Admitir al mempool (validación) | 1.545 | 323.7 |
| Minar, validar y aplicar bloques | 0.515 | 970.9 |
| Total | 2.971 | 168.3 |

RAM: proceso 35.3 MiB (pico 35.8 MiB).

TPS con PBFT, medido con `scripts/bench_rpi.py --consenso pbft` (perfil completo, mismo equipo,
2026-11-25; 500 TX `TOKEN_TRANSFER` en 10 bloques, 4 réplicas en memoria, f=1). Es una sola corrida,
sin repetir:

| Fase | Segundos | TX/s |
|---|---:|---:|
| Construir y firmar | 1.06 | 471.8 |
| Admitir al mempool de las 4 réplicas | 6.984 | 71.6 |
| Consenso PBFT (commit con certificado) | 3.937 | 127.0 |
| Total | 11.981 | 41.7 |

Latencia de commit por bloque: mediana 391.2 ms, p95 445.2 ms (10 bloques).
