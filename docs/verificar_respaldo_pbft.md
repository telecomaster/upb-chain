# Verificar un respaldo PBFT fuera de línea

Use `scripts/verificar_respaldo_pbft.py` antes de instalar una copia de SQLite en
un nodo. Obtenga por separado el SHA-256 del manifiesto PBFT de confianza y el
punto de control certificado: génesis, altura y hash de punta. Tenga a mano el
ID de una credencial sintética, el estado público esperado y los identificadores
de sus transacciones confirmadas. Para el punto de altura 7 de #46, la red es
`upb:pbft`, la activación de transferencias es 3, la dificultad inicial es 16,
el intervalo de fotos es 100 y el estado esperado es `REVOKED`.

En Windows, descifre los dos archivos de la misma réplica, `node_N.zip.dpapi`
y `node_N.restore.zip.dpapi`, según el procedimiento de #46. Hágalo en una carpeta
privada con la cuenta y el perfil de Windows que crearon los respaldos. Guarde
cada ZIP descifrado con un nombre nuevo y conserve los archivos originales.

```powershell
venv\Scripts\python.exe scripts\verificar_respaldo_pbft.py $zipMetadatos `
  --respaldo-base $zipBase --base-cifrada $archivoDpapiOriginal `
  --sha256-manifiesto $shaManifiestoDeConfianza --genesis $hashGenesis `
  --altura 7 --punta $hashPuntaCertificada --chain-id upb `
  --activacion-transferencias 3 --dificultad 16 --intervalo-fotos 100 `
  --credencial $idSintetico --estado REVOKED `
  --tx-alta $txAlta --tx-emision $txEmision --tx-revocacion $txRevocacion
```

`--base-cifrada` coteja el nombre y SHA-256 del archivo DPAPI original de la base.
En este modo, la CLI también coteja el SHA-256 del ZIP descifrado indicado en
`--respaldo-base`. Si recibió un ZIP único o un directorio con exactamente
`chain.db`, `replicas.json`, `restauracion.json` y `checkpoint.json`, indíquelo
como primer argumento y omita `--respaldo-base`. En ambos modos se comprueban
los SHA-256 de SQLite y del manifiesto. Use una copia cerrada y autocontenida,
creada por la API de respaldo SQLite. Un directorio con diarios SQLite u otros
archivos adicionales se rechaza.

La copia temporal admite hasta 256 MiB para SQLite y hasta 1 MiB por archivo
de metadatos. El tamaño máximo de cada ZIP es la suma de los límites de
sus entradas más 1 MiB de margen. Para una base mayor, compruebe el espacio
disponible del directorio temporal y ajuste `--max-base-mib` al tamaño necesario.

La CLI abre una copia temporal, comprueba la integridad de SQLite y reproduce
la cadena completa con los parámetros esperados. Comprueba los certificados de
los bloques, las inclusiones Merkle y el estado público de la credencial.
La salida JSON contiene altura, génesis, punta, recuentos y estados, sin
identificadores de credencial ni rutas. La expiración se evalúa con el reloj
del equipo que ejecuta la CLI. Si el código de salida es distinto de
cero, detenga la restauración y coteje los insumos. Al terminar, retire los
ZIP descifrados del área de trabajo según el procedimiento de custodia.

La verificación reproduce la cadena y reconstruye las fotos de estado en
una copia desechable. Al instalar la base restaurada, arranque primero el nodo
con `REVALIDATE_ON_START=full` y la configuración operativa de confianza.
Vuelva al modo `fast` tras completar ese arranque y verificar el nodo.
