# Ensayo de restauración PBFT en Raspberry Pi 5

El 10 de diciembre de 2026 a las 22:07:41 UTC terminó el ensayo de respaldo y
restauración en las dos Raspberry Pi 5 del laboratorio, con el commit `973b28b`.
Las cuatro unidades académicas estaban activas al inicio. Se respaldó cada
`chain.db` en caliente mediante la API de respaldo de SQLite, abriendo el origen
en modo de solo lectura. Cada copia se restauró en un directorio privado y
se validó con la configuración de su réplica, en modo de reproducción completa
y sin arrancar un nodo ni abrir puertos. El ensayo no ordenó detener ni reiniciar
las unidades académicas.

| Equipo | Réplica | Tamaño (bytes) | Respaldo (s) | Copia y validación (s) | Altura restaurada | Firmas válidas en el certificado de altura 4 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Pi 1 | `node_1` | 77 824 | 0,019 | 0,049 | 4 | 3 |
| Pi 1 | `node_2` | 77 824 | 0,083 | 0,039 | 4 | 3 |
| Pi 2 | `node_3` | 77 824 | 0,020 | 0,050 | 4 | 3 |
| Pi 2 | `node_4` | 77 824 | 0,072 | 0,039 | 4 | 3 |

Las cuatro copias reprodujeron cuatro bloques después del génesis. Todas
coincidieron en el génesis
`5aaf08e12cacfc76329174fe7ac6d8348e2665df3e6fef2037aae5fa5dfb262f`
y en la punta de altura 4
`a22cc14d996e99634a4fc6e86de98489377f84ada58a098a2cc94dc5dab316d9`,
el hash esperado del piloto. El certificado de altura 4 corresponde a la vista 0
y cumple el cuórum de tres miembros del conjunto PBFT de cuatro réplicas.

Los tiempos corresponden a bases de 77 824 bytes y a una ejecución por réplica.
El ensayo cubre la restauración local del historial certificado. Quedan fuera la
recuperación de archivos externos a SQLite, la recuperación desde otro equipo,
la reincorporación a la red y el tiempo de recuperación ante la pérdida de una Pi.

## Repetir el ensayo

En cada Pi, obtener el `WorkingDirectory` y el `EnvironmentFiles` de las unidades
académicas con `systemctl show -p WorkingDirectory -p EnvironmentFiles UNIDAD`.
Usar el directorio y entorno virtual del servicio. Tomar como referencia el
hash previamente certificado de la altura que se quiere comprobar. Este ejemplo
usa la altura 4 registrada arriba. Cambiar los dos identificadores a `node_3` y
`node_4` en la segunda Pi, y ajustar las rutas de los archivos de entorno según
lo que informe systemd. Ejecutar con un usuario autorizado a leerlos.

```bash
umask 077
git rev-parse HEAD
systemctl is-active upbchain-node_1 upbchain-node_2
venv/bin/python - node_1 node_2 <<'PY'
from contextlib import closing
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import perf_counter
import sys

from blockchain.consensus.pbft import ReplicaSet
from blockchain.core.chain import Blockchain
from config import Settings
from scripts.exportar_cadena import respaldar_sqlite

altura = 4
hash_esperado = "a22cc14d996e99634a4fc6e86de98489377f84ada58a098a2cc94dc5dab316d9"

for nodo in sys.argv[1:]:
    entorno = Path("data/pbft-lan/nodes") / f"{nodo}.env"
    if not entorno.is_file():
        raise RuntimeError(f"Falta el archivo de entorno de {nodo}")
    ajustes = Settings(_env_file=entorno)
    if ajustes.node_id != nodo or ajustes.consensus != "pbft":
        raise RuntimeError(f"Configuración PBFT inesperada para {nodo}")
    replicas = ReplicaSet.from_file(ajustes.pbft_replicas_file)
    if replicas.n != 4 or replicas.quorum != 3 or replicas.get(nodo) is None:
        raise RuntimeError(f"Membresía PBFT inesperada para {nodo}")

    with TemporaryDirectory(prefix=f"upbchain-restauracion-{nodo}-") as temporal:
        raiz = Path(temporal)
        respaldo = raiz / "respaldo.db"
        restauracion = raiz / "restauracion"
        restauracion.mkdir(mode=0o700)
        inicio = perf_counter()
        respaldar_sqlite(Path(ajustes.data_dir), respaldo)
        tiempo_respaldo = perf_counter() - inicio
        inicio = perf_counter()
        copyfile(respaldo, restauracion / "chain.db")
        with closing(Blockchain(
            node_id=nodo,
            data_dir=str(restauracion),
            initial_difficulty=ajustes.mining_difficulty,
            revalidate_on_start="full",
            snapshot_interval=ajustes.snapshot_interval,
            consensus=ajustes.consensus,
            replica_set=replicas,
            chain_id=ajustes.chain_id,
            transfer_activation_height=ajustes.transfer_activation_height,
            mempool_max=ajustes.mempool_max,
            mempool_max_per_sender=ajustes.mempool_max_per_sender,
        )) as cadena:
            if cadena.height < altura or cadena.chain[altura].hash != hash_esperado:
                raise RuntimeError(f"Punto de control inesperado en {nodo}")
            if cadena.replayed_on_start != cadena.height:
                raise RuntimeError(f"Reproducción incompleta en {nodo}")
            certificado = cadena.certificates.get(altura)
            valido, motivo = cadena.check_certificate(cadena.chain[altura], certificado)
            if not valido:
                raise RuntimeError(f"Certificado inválido en {nodo}. {motivo}")
            firmas = len({voto["replica"] for voto in certificado["commits"]})
            print(f"{nodo} bytes={respaldo.stat().st_size} respaldo_s={tiempo_respaldo:.3f} "
                  f"validacion_s={perf_counter() - inicio:.3f} altura={cadena.height} "
                  f"replay={cadena.replayed_on_start} génesis={cadena.chain[0].hash} "
                  f"punta={cadena.last_block.hash} punto={hash_esperado} "
                  f"vista={certificado['view']} firmas={firmas}")
PY
systemctl is-active upbchain-node_1 upbchain-node_2
```
