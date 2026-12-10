# Carga concurrente PBFT (#47)

## Medición en dos Raspberry Pi por LAN

El 10 de diciembre de 2026 se ejecutó la revisión `7305992` en dos Raspberry Pi 5
Model B Rev 1.1. Cada fase usó una red temporal con dos réplicas y dos bases
SQLite por equipo. El P2P usó mTLS entre las direcciones LAN de las Pi. El
cliente accedió al HTTP de loopback por túneles SSH. Las cuatro réplicas
académicas respondieron `ok` a altura 4 en las lecturas antes, durante ambas
fases y después.

El cliente programó 32 votos sintéticos por fase, uno cada 1,5 s, con sondeo
cada 0,5 s y hasta 10 s de drenaje. El criterio fijado antes del ensayo exigía
32 votos certificados por fase, cero votos rechazados u omitidos, un p95 de
hasta 2500 ms por fase y al menos una consulta de analítica exitosa bajo carga.
El cliente verificó la prueba de inclusión en las cuatro réplicas y el
certificado PBFT de cada voto. El [JSON de la corrida](2026-12-10-carga-concurrente-47-lan.json)
conserva los conteos y percentiles del cliente.

| Fase | Duración (s) | Certificados / programados | Votos certificados / s | Mediana (ms) | p95 (ms) | Lecturas HTTP | Analítica HTTP 200 / 503 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Sin analítica | 47,137 | 32 / 32 | 0,679 | 768,618 | 1072,237 | 677 | 0 / 0 |
| Con analítica | 46,926 | 32 / 32 | 0,682 | 709,182 | 2047,396 | 733 | 59 / 5 |

Ambas fases cumplieron el criterio. Se admitieron todos los votos sin
omisiones, rechazos ni respuestas ambiguas. Los cinco 503 fueron respuestas a
consultas de analítica. La fase con analítica dejó 452,604 ms de margen frente
al presupuesto de p95 bajo la carga medida.

La [línea de base del #4](../benchmark_hardware.md#confirmación-pbft-en-lan-con-y-sin-consultas-de-analítica-4)
certificó los mismos 32 votos por fase a 0,5 votos/s y observó p95 de 1672,540 ms
sin analítica y 1484,444 ms con analítica. El #47 ofreció aproximadamente
0,667 votos/s y observó p95 de 1072,237 y 2047,396 ms, respectivamente. La tasa
de llegada y la revisión cambiaron entre campañas. Cada p95 corresponde a la
observación 31 de 32 ordenadas de menor a mayor. Estos resultados cuantifican
el margen observado a esta tasa y con esta configuración. Estimar capacidad
máxima o aislar el efecto de la analítica requiere otras tasas y repeticiones
con el orden de las fases alternado.

## Comprobación en una Raspberry Pi

El 10 de diciembre de 2026 se ejecutaron dos fases desechables en la Pi 2 con
Raspberry Pi OS ARM64, Python 3.11.2 y revisión `973b28b`. Cada fase usó cuatro
procesos y cuatro bases SQLite temporales. El cliente HTTP y el P2P usaron
loopback sin mTLS. Se comprobó la salud del servicio académico en la Pi
inmediatamente antes y después.

Se programaron 32 votos sintéticos por fase, uno cada dos segundos, con sondeo
cada 0,5 s y hasta 10 s de drenaje. El presupuesto fijado antes de la ejecución
exigía 32 votos certificados sin rechazos ni omisiones y un p95 de hasta 2500 ms
en cada fase. El cliente verificó las pruebas de inclusión en las cuatro réplicas
y el certificado PBFT de cada voto.

| Fase | Duración (s) | Certificados / programados | Votos certificados / s | Mediana (ms) | p95 (ms) | Lecturas HTTP | Analítica HTTP 200 / 503 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Sin analítica | 62,487 | 32 / 32 | 0,512 | 382,263 | 671,638 | 837 | 0 / 0 |
| Con analítica | 62,492 | 32 / 32 | 0,512 | 396,013 | 697,171 | 901 | 37 / 27 |

Ambas fases cumplieron el presupuesto. Hubo cero votos omitidos o rechazados.
Los 503 corresponden a solicitudes de analítica y se contabilizan por separado
de los votos. Los votos certificados por segundo se calculan sobre la duración
efectiva, que incluye el drenaje utilizado y excluye el arranque.

La fase con analítica quedó 1802,829 ms por debajo del presupuesto de p95 en
esta corrida. Este margen corresponde a una pareja de fases en orden fijo, una
tasa de llegada y cuatro procesos en un solo equipo.

## Cómo repetir el ensayo en LAN

1. Reservar dos puertos HTTP de loopback y dos puertos P2P de la interfaz privada
   en cada Pi y fase. Usar dos Raspberry Pi con la misma revisión y conservar la
   misma configuración entre fases. Registrar revisión, hardware, arquitectura,
   política mTLS, cadencia, drenaje y el presupuesto antes de enviar votos.
2. Preparar directorios temporales privados y dos redes con distintos dominios
   `upb-bench-47-base` y `upb-bench-47-analitica`. Generar cuatro identidades
   nuevas por red con `scripts/crear_llave_replica.py`, en orden de primario
   seguido de las otras tres réplicas. Crear una CA por red con
   `scripts/crear_ca.py` y emitir un certificado por réplica con
   `scripts/emitir_cert_nodo.py`, con SAN para su IP LAN. Cada equipo recibe la
   lista pública íntegra, el certificado de CA y únicamente las llaves y
   certificados de sus dos réplicas. Conservar la llave de CA en el equipo que
   preparó los paquetes.
3. Iniciar dos procesos por equipo en el directorio temporal de la fase. Cada
   proceso usa su propio `DATA_DIR`, `NODE_ID`, `NODE_HOST`,
   `NODE_ADVERTISE_HOST`, `NODE_PORT`, `PBFT_KEY_FILE` y
   `PBFT_REPLICAS_FILE`. Usar `CONSENSUS=pbft`, `CHAIN_ID` de la fase,
   `TRANSFER_ACTIVATION_HEIGHT=1`, `P2P_TLS=on` con el `P2P_TLS_DIR`
   correspondiente, `ANCHOR_INTERVAL=0`, `FEDERATED_AI=off` y
   `WEB_PROFILE=local`. Partir de un entorno limpio, sin la llave de autoridad
   y sin cargar el `.env` académico. Con `PYTHONPATH` apuntando al checkout y
   su entorno virtual, iniciar `python -B -m uvicorn api.app:app` con un solo
   trabajador por réplica y `--host 127.0.0.1 --port <puerto-HTTP>`. En el ensayo se usó
   prioridad `nice -n 12` y se limitaron OpenMP y OpenBLAS a un hilo por proceso.
4. Reenviar los cuatro puertos HTTP de cada fase al loopback del cliente por SSH.
   Construir un manifiesto por fase según la cabecera de
   `scripts/experiments/latencia_pbft.py`. Usar
   `p2p_address_scope="private-lan"`, direcciones P2P privadas RFC 1918 y URL
   HTTP de loopback. No incluir claves privadas. Comprobar que las cuatro
   réplicas tienen tres pares y registrar la salud académica por separado.
5. Ejecutar el cliente en una terminal y hacer el recambio al aviso. Detener la
   primera red antes de iniciar la segunda. Comprobar otra vez los tres pares
   por réplica antes de confirmar el recambio.

   ```text
   python scripts/experiments/latencia_pbft.py base.json analitica.json --votes 32 --interval 1.5 --drain 10 --secuencial
   ```

6. Conservar el JSON de la ejecución y las comprobaciones de salud académica
   antes, durante ambas fases y después. Detener únicamente los procesos
   temporales y retirar sus túneles, directorios y llaves de ensayo. Comparar
   con #4 usando el mismo criterio de certificación y registrar la diferencia
   en tasa de llegada. Si se interrumpe una fase, conservar los conteos
   parciales con su motivo y abstenerse de imputar las confirmaciones faltantes.
