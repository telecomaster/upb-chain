# Credenciales como Verifiable Credentials (P2-3)

Capa de **exportación e interoperabilidad**: no cambia el consenso ni lo que va en la cadena.
El formato está *alineado con* W3C Verifiable Credentials Data Model 2.0, Open Badges 3.0 y
`did:web`. **No está certificado ni validado** contra los esquemas/validadores oficiales (ver
"Qué está y qué no está validado").

Código: `blockchain/contracts/vc_export.py` (funciones puras), endpoints en `api/app.py`,
verificador independiente `scripts/verificar_vc.py` (solo biblioteca estándar; no importa `blockchain`).

## Compartir un diploma firmado sin revelar la nota

En **Billetera → Credenciales**, el estudiante elige **Descargar diploma firmado sin nota**
y envía ese JSON al empleador. El archivo también se descarga desde
`GET /credentials/{id}/diploma` después de confirmar la emisión. Contiene la transacción
`CREDENTIAL_ISSUE` original, firmada por el emisor, con título, programa, fecha y dirección
del estudiante. El nombre y la nota quedan en el registro privado del estudiante. El diploma
solo lleva el compromiso criptográfico de esos campos. Las emisiones existentes se pueden
descargar sin volver a firmarlas. El archivo usa el formato nativo de UPB-Chain.

El empleador obtiene la dirección pública del emisor por un canal institucional de confianza
y ejecuta desde la raíz del proyecto:

```powershell
venv\Scripts\python.exe -m scripts.verificar_diploma diploma.json --emisor DIRECCION_DEL_EMISOR
venv\Scripts\python.exe -m scripts.verificar_diploma diploma.json --emisor DIRECCION_DEL_EMISOR --nodo ORIGEN_DE_VERIFICACION
```

La primera orden comprueba localmente la firma, el contenido y la correspondencia con el
emisor esperado. En la segunda, usa la URL base del sitio de confianza que abre el QR o la
de un nodo de confianza. La CLI consulta el estado en el origen elegido y contrasta la
transacción de emisión. Un archivo auténtico puede seguir circulando después de una
revocación. El código de salida es 0 para
firma verificada y estado confirmado, 3 para firma verificada con estado desconocido y 1
para rechazo o estado no vigente. El archivo por sí solo identifica al estudiante por su
dirección de billetera.

El QR público abre un resumen con el título, la institución, la fecha y el estado actual.
El empleador puede desplegar el programa y el registro en cadena. Esta presentación toma
como referencia el [visor de Europass](https://europass.europa.eu/en/stakeholders/european-digital-credentials/using-european-digital-credentials-learning).
En Europass, el titular también puede elegir una fecha límite para un enlace compartido.
En UPB, el QR identifica un registro público permanente. Un enlace temporal tendría sentido
para una presentación privada elegida por el estudiante; su vencimiento limitaría el acceso
al enlace y las copias ya descargadas seguirían en poder de sus destinatarios.

## Entregar un diploma Open Badges 3.0 al estudiante

El emisor descarga el diploma nativo y ejecuta la orden en el equipo que custodia su llave RSA
institucional (PEM local, RSA de 2048 bits o más). La dirección UPB esperada se obtiene del registro
institucional. La orden verifica la firma de origen y consulta un nodo de confianza para confirmar
que la misma transacción sigue vigente. PyJWT firma la nueva credencial como JWS compacto con RS256.
El emisor entrega el archivo `.jwt` al estudiante; se puede abrir en el visor de 1EdTech.

Para uso institucional se publica el perfil y su JWK **pública** en el dominio HTTPS de la
institución. El parámetro `--kid` identifica esa llave. El visor necesita poder resolverla y
el empleador debe reconocer el perfil emisor. Los datos académicos exportados son título,
programa, tipo y fechas. El estudiante queda identificado por su billetera.

El laboratorio ejecuta cuatro réplicas PBFT en dos Raspberry Pi. Distribuir las réplicas
entre cuatro equipos físicos conserva los requisitos de verificación externa: la institución
debe controlar el dominio HTTPS y autorizar la llave del emisor. La API de los nodos permanece
en la red de confianza.

### Publicar y comprobar revocación con Bitstring Status List

Desde la raíz del proyecto, inicialice una sola vez el registro privado por lista. Use el mismo
emisor, perfil y llave al emitir y al refrescar. El perfil, la JWK y la lista deben estar en el
mismo origen HTTPS. Sirva la salida de `actualizar` como archivo estático en la URL de la lista,
con `Content-Type: application/vc+jwt` y `Cache-Control: no-store`. Mantenga el registro y la
llave en el equipo emisor. [Configuración de publicación en Nginx](emisor_openbadge.md).

```powershell
$identidad = @('--emisor', 'DIRECCION_UPB', '--perfil', 'https://credenciales.example/emisores/upb', '--kid', 'https://credenciales.example/claves/rsa-01.jwk', '--llave', 'RUTA_AL_PEM')
$registro = 'data/openbadge-estado.sqlite'
$nodo = 'http://127.0.0.1:8000'
venv\Scripts\python.exe -m scripts.estado_openbadge $registro @identidad iniciar https://credenciales.example/estado/revocacion.jwt
venv\Scripts\python.exe -m scripts.emitir_openbadge diploma.json diploma.jwt @identidad --nodo $nodo --registro-estado $registro
venv\Scripts\python.exe -m scripts.estado_openbadge $registro @identidad actualizar revocacion.jwt --nodo $nodo
```

Publique la lista antes de entregar el diploma. Para entregar el SVG desde la billetera, cree el directorio
`<DATA_DIR>/openbadges` del nodo de publicación de la red emisora. Pase ese directorio existente
como segundo argumento de `scripts.emitir_openbadge` en lugar de `diploma.jwt`. El emisor
genera `<tx_id>.svg` con el JWT firmado dentro del elemento de credencial OB3. Si firma
en otro equipo, entregue el SVG terminado una vez al directorio de publicación. En la LAN,
las réplicas sincronizan los SVG en segundo plano. Una réplica muestra el enlace cuando
tiene tanto la emisión confirmada en su cadena como el archivo completo en su directorio.
Si el estudiante cambia de nodo justo después de la emisión, puede actualizar la billetera
después de la siguiente sincronización.
En **Billetera → Credenciales** aparece **Descargar Open Badge firmado (SVG)** cuando el
archivo está disponible. El empleador abre ese mismo SVG y comprueba la lista vigente.
Una revocación cambia la lista y conserva el diploma que recibió el estudiante.
El contenido autenticado es el JWT incrustado. El empleador debe abrir la imagen en un
verificador Open Badges para comprobar su firma, titular y estado.

### Configurar la réplica de SVG en una LAN

Elija un directorio de publicación por cadena. En cada equipo, configure los destinos
con los `DATA_DIR` de las réplicas que comparten el génesis y el consenso del emisor.
El trabajador añade `openbadges/` a cada destino. La instancia PoW independiente
usa su propio directorio. La lista de revocación sigue teniendo una sola URL en el
JWT firmado; el empleador consulta esa URL incluso si descargó el SVG de otra réplica.

Instale [el trabajador](../scripts/replicar_openbadges.py) en
`/usr/local/lib/upb-chain/replicar_openbadges.py` y las
[unidades de systemd](../deploy/systemd/) en `/etc/systemd/system/`.
Cree `/etc/upb-chain/openbadge-replica-pbft.json` en cada equipo. En el equipo
emisor, use rutas absolutas a los directorios de datos, por ejemplo:

```json
{"origen": "/srv/upb/emisor", "destinos": ["/srv/upb/replica-local"]}
```

En otro equipo, configure un origen de solo lectura por rsync. El alias del
ejemplo representa exclusivamente el directorio de SVG publicados:

```json
{"remoto": "publicador:./", "config_ssh": "/etc/upb-chain/transporte.conf", "destinos": ["/srv/upb/replica-a", "/srv/upb/replica-b"]}
```

Use una llave dedicada para el transporte. En el emisor, limite su entrada en
`authorized_keys` a la dirección privada del receptor con `from=`, desactive
reenvíos y terminal con `restrict` y fije el comando `rrsync -ro` sobre el
directorio de publicación. En el receptor, seleccione esa llave con
`IdentitiesOnly yes` y fije la clave del servidor en el archivo de hosts
conocidos del servicio. Configure `User=` en un *drop-in* del servicio
para que el trabajador pueda leer el origen y el nodo pueda leer los SVG creados
con permisos privados. Cree los subdirectorios `openbadges` de destino y concédales
escritura mediante `ReadWritePaths=` en ese mismo *drop-in*. Dé al usuario
del servicio permiso de lectura sobre la configuración JSON y la llave de
transporte. El servicio mantiene una caché privada para las descargas incrementales.

Ejecute `systemctl daemon-reload` y `systemctl enable --now upbchain-openbadge-replica@pbft.timer`.
El temporizador vuelve a ejecutar el trabajador unos 15 segundos después de cada intento.
Un corte de red conserva las descargas ya disponibles. Si dos archivos distintos
reclaman la misma transacción, el servicio conserva el primero y registra el conflicto
en `journalctl -u upbchain-openbadge-replica@pbft.service`.

### Verificación en el laboratorio

En el ensayo LAN del 30 de noviembre de 2026, un emisor de laboratorio publicó una sola
vez el diploma de una cuenta sintética en una cadena aislada. El estudiante descargó
el SVG desde la billetera en Chromium, abrió la misma cuenta en el segundo nodo y
repitió la descarga tras ejecutar el trabajador de réplica. Ambos archivos coincidieron
byte por byte. Una prueba separada del temporizador también reprodujo el SVG íntegro
desde el directorio de publicación en la LAN. En el segundo equipo, OpenBadgesLib 4.6.5 obtuvo la llave del perfil
por HTTPS con un certificado de laboratorio de confianza. Aceptó el diploma vigente
y rechazó el mismo archivo después de que ambos nodos confirmaran la revocación y el
emisor actualizara la lista firmada. En ambas verificaciones consultó la lista por
HTTPS. Se comprobó la ausencia del nombre y de la nota en el SVG y en el JWT.
Al alterar la firma incrustada, el verificador indicó firma inválida. Al desconectar
el servicio de estado y exigir la consulta de la lista, indicó que no pudo obtenerla
y dejó el diploma sin verificar.

La lista contiene 131 072 bits y se firma como
un JWS RS256. SQLite asigna un índice aleatorio persistente por emisión. La lista pública contiene
los bits comprimidos y omite las direcciones, los motivos de revocación y los datos académicos.
Conserve una copia de seguridad del registro y nunca reinicialice índices bajo una URL ya
distribuida. Para emitir con otra llave, mantenga accesibles la llave pública y la lista de
los diplomas existentes, y use otro registro y URL para las nuevas emisiones.

Vuelva a ejecutar `actualizar` y publique la salida tras una revocación confirmada y antes
de que venza la lista vigente. La actualización consulta todas las entradas aún vigentes al
nodo de confianza. Si falta una emisión o falla la consulta, el comando falla y conserva
la última salida. El bit de una revocación confirmada permanece marcado aunque el nodo
cambie de rama después. El verificador necesita la lista publicada más reciente para
detectar una revocación nueva. Cada lista vence a las 24 horas de su firma y una lista anterior
todavía vigente puede omitir revocaciones posteriores.

Para verificar localmente, descargue la lista vigente y obtenga la JWK pública y el perfil
por un canal institucional de confianza. Este comando verifica ambas firmas, las vigencias
y el bit de revocación, sin consultar la API de UPB-Chain.

```powershell
node scripts/verificar_estado_openbadge.mjs diploma.jwt estado.jwt emisor.jwk https://credenciales.example/emisores/upb https://credenciales.example/claves/rsa-01.jwk
```

El código de salida es 0 para un índice vigente según la lista presentada, 1 para revocación
y 2 para verificación fallida. Si no hay una lista vigente y verificable, el estado queda
desconocido. Esta prueba cubre el perfil de emisión de UPB-Chain.

Para comprobar el SVG descargado desde la billetera, usa el comando de Python con los
mismos archivos de estado y llave. Extrae la credencial firmada y aplica las mismas
comprobaciones con Node.js. Ambos programas operan sobre los archivos locales.

```powershell
venv\Scripts\python.exe scripts\verificar_estado_openbadge_svg.py diploma.svg estado.jwt emisor.jwk https://credenciales.example/emisores/upb https://credenciales.example/claves/rsa-01.jwk
```

La prueba de integración emite una credencial sintética, revoca en el nodo y comprueba el
mismo diploma con las listas de ambos estados. El ensayo opcional ejecuta además
`checkStatus` de Digital Bazaar 2.0.1 sobre los contenidos ya autenticados con PyJWT.
Comprueba el enlace, el emisor, el propósito y el bit de la lista. La biblioteca recibe los
contenidos locales del JWS y su verificación de pruebas Data Integrity se desactiva para este
ensayo. La prueba no requiere publicar archivos ni enviarlos a un servicio externo.

También se probó el mismo diploma con OpenBadgesLib Verifier 4.6.5. Su función
`verify_badge` rechazó el archivo `.jwt` directo por formato de entrada. Se usó su
función `bake_svg` para incorporar el JWT firmado a un SVG. Con la llave pública de
prueba como ancla de confianza y las listas firmadas suministradas mediante el callback
de descarga, el verificador aceptó el SVG con la lista vigente y rechazó el mismo SVG
con la lista posterior a la revocación. El ensayo cubre el motor del verificador; la
importación en una billetera de usuario y la descarga desde el dominio institucional
requieren pruebas de extremo a extremo.
[Versión del verificador ensayada](https://github.com/luisgf/openbadgeslib/blob/37fd11944e076df7da7190e0c72ea23e214e620f/openbadgeslib/verify.py).

```powershell
$prueba = Join-Path $env:TEMP 'upb-ob3-interoperabilidad'
npm install --prefix $prueba --ignore-scripts --no-audit --no-fund @digitalbazaar/vc-bitstring-status-list@2.0.1
$env:UPB_OB3_BITSTRING_MODULE = Join-Path $prueba 'node_modules/@digitalbazaar/vc-bitstring-status-list/lib/index.js'
venv\Scripts\python.exe -m pytest tests/test_openbadge.py -q
Remove-Item Env:UPB_OB3_BITSTRING_MODULE
```

[W3C Bitstring Status List](https://www.w3.org/TR/vc-bitstring-status-list/) ·
[W3C JOSE y COSE para VC](https://www.w3.org/TR/vc-jose-cose/) ·
[Guía de certificación de 1EdTech](https://www.imsglobal.org/spec/ob/v3p0/cert/#verification-and-status) ·
[Implementación de Digital Bazaar](https://github.com/digitalbazaar/vc-bitstring-status-list)

Los diplomas de la muestra histórica usan `--base-publica` para referenciar el estado
nativo de UPB-Chain. Esa opción sigue disponible para repetir el ensayo original. Si se omite
`--kid` en ese modo, la cabecera contiene la JWK pública. Un diploma antiguo necesita
reemitirse para incorporar la entrada de estado W3C.

### Resultado del ensayo de 1EdTech, 30 de noviembre de 2026

| Entrada o prueba | Resultado observado |
| --- | --- |
| [Diploma sintético firmado](conformidad_ob3/muestra.jwt) enviado a `OB30Inspector` | `VALID`, 15 comprobaciones ejecutadas, 0 errores, advertencias y excepciones. [Informe original](conformidad_ob3/informe.json). |
| Mismo JWT con el título del logro alterado y la firma original | `FATAL` en la verificación de la firma RSA. [Informe original](conformidad_ob3/informe_alterada.json). |
| Revocación | La muestra histórica señala el estado mediante el tipo propio `urn:upb-chain:status`. El ensayo público cubre esa muestra. La comprobación de Bitstring Status List se ejecutó por separado con las pruebas reproducibles descritas arriba. |
| Identidad institucional, entrega y certificación formal | Pendientes. Se usaron una llave efímera, un perfil de ejemplo y una billetera sintética. El proceso formal exige acceso organizacional, emisión al destinatario indicado por 1EdTech y las pruebas de intercambio que correspondan al perfil. |

Para repetir el ensayo público desde la raíz del repositorio:

```powershell
curl.exe -F "file=@docs/conformidad_ob3/muestra.jwt;type=text/plain" "https://vc.1ed.tech/api/validate?validatorId=OB30Inspector"
```

[Especificación de Open Badges](https://standards.1edtech.org/open-badges/specifications/standards/v3p0) ·
[Verificador público](https://vc.1ed.tech/) ·
[Pruebas formales de certificación](https://certification.imsglobal.org/certification/verifiable-credentials/org.1edtech.ob.v3p0.testspec/instructions) ·
[Estado de las evidencias del emisor](conformidad_ob3/emisor.md)

## did:web de la UPB

`GET /.well-known/did.json` publica el documento DID. Dominio: `DID_WEB_DOMAIN` (p. ej.
`upb.edu.bo`); si está vacío, el host de `PUBLIC_BASE_URL` o el del request (el puerto se codifica
`%3A`, como pide did:web). **did:web exige servir ese archivo por HTTPS en ese dominio**
(`https://upb.edu.bo/.well-known/did.json`): el nodo habla HTTP, así que el despliegue en la Pi
debe poner un proxy inverso con TLS (y un dominio real) delante. Eso no está hecho aquí.

Cada llave es un `verificationMethod` `did:web:<dominio>#<dirección UPB>` de tipo `JsonWebKey`
(`kty: EC`, `crv: secp256k1`, `x`/`y` en base64url) para la autoridad y cada emisor registrado.
Las llaves públicas salen de las TX firmadas ya confirmadas (la cadena no guarda la llave al
registrar un emisor): un emisor registrado que aún no firmó ninguna TX no aparece hasta que lo haga.

## Endpoints

- `GET /credentials/{id}/vc`: la VC. 404 si la credencial no está confirmada.
- `POST /credentials/{id}/vc/disclose` con `{private_record, fields}` (igual que P1-2): VC con los
  campos privados elegidos, su sal y su prueba Merkle. 400 si el registro no reproduce el
  `fields_root` en cadena. El nodo no guarda el registro privado.

## Decisión de firma

**La VC se entrega sin `proof` propio.** El nodo no guarda la llave del emisor (la TX se firma en
el cliente, P1-2), así que no puede firmar la VC, y no se inventa una suite de firma. La prueba de
emisión es el **ancla en cadena** (`evidence` de tipo `UPBChainAnchor`): la TX `CREDENTIAL_ISSUE`
firmada por el emisor, el bloque que la contiene y la prueba Merkle. Consecuencia: una VC por sí
sola no se puede comprobar sin consultar un nodo; no es verificable sin conexión. Una firma
`ES256K` (JWS) hecha por el emisor/estudiante queda como trabajo futuro.

## Mapeo cadena → VC

| Cadena (`AcademicCredential`) | VC |
|---|---|
| `credential_id` | `id` = `{base}/credentials/{id}/vc`; `achievement.id` = `urn:upb-chain:credential:{id}` |
| `issuer_address` | `issuer.id` = `did:web:<dominio>#<dirección>` (id del `verificationMethod`) |
| `institution` | `issuer.name` |
| `student_address` | `credentialSubject.id` = `urn:upb-chain:address:<dirección>` |
| `degree` / `program` | `achievement.name` / `achievement.program`, `description` |
| `credential_type` | `achievement.achievementType` (DEGREE→Degree, POSTGRADE→MasterDegree, CERTIFICATION→Certificate, TRANSCRIPT→Diploma, AWARD→Achievement) |
| `issue_date` / `expiry_date` | `validFrom` / `validUntil` (fecha + `T00:00:00Z`: la cadena guarda solo el día) |
| estado (`/credentials/verify/{id}`) | `credentialStatus` tipo `UPBChainStatus` (instantánea + `id` con el estado vigente) |
| `tx_hash`, bloque, Merkle, `fields_root` | `evidence[0]` tipo `UPBChainAnchor`: `txId`, `blockIndex`, `blockHash`, `merkleRoot`, `leaf`, `merkleProof`, `fieldsRoot` |
| campos privados revelados | `credentialSubject.upbDisclosure` tipo `UPBSaltedFieldDisclosure`: `{fieldsRoot, revealed:[{name, value, salt, proof}]}` |

Los términos propios (`UPBChainAnchor`, `UPBChainStatus`, `UPBSaltedFieldDisclosure`...) caen bajo un
`@vocab` `https://<dominio>/ns/upb-chain#` que **no está publicado**.

## Cómo compartir campos desde la billetera

1. Abre la billetera que recibió la credencial y carga el JSON del registro privado
   que te entregó el emisor.
2. Marca los campos que quieras compartir y descarga el paquete de divulgación.
   La billetera comprueba la raíz de los campos contra la credencial de tu cuenta.
   El archivo incluye los valores y las sales de los campos marcados, junto con sus pruebas.
3. Envía el paquete y el ID de la credencial al verificador. Tras consultar el ID
   en el kiosco, el verificador puede abrir el paquete y comprobar cada campo divulgado.

Conserva el registro original en privado. La billetera lo lee en el navegador y
limpia la selección al cambiar de cuenta u olvidar la billetera.

## Cómo verifica un empleador

```
venv\Scripts\python.exe scripts\verificar_vc.py credencial.json http://nodo:8000
```

Comprueba contra el nodo indicado: (1) la llave del emisor está en `did.json` y es la que firmó la
TX; (2) el hash del bloque se recalcula, la TX está en él y la prueba Merkle la enlaza con la
raíz; el payload en cadena coincide con la VC; (3) la credencial no está revocada ni expirada;
(4) si hay divulgación, cada campo (valor + sal + prueba) pertenece al `fields_root` en cadena.
Salida 0 solo si todo pasa. El nodo consultado es la fuente de confianza: no se comprueba la
firma ECDSA de la TX ni que el bloque esté en la cadena canónica de otros nodos.

## Qué está y qué no está validado

- Validado por tests propios (`tests/test_vc_export.py`): forma de `did.json` y que las llaves son
  las de los emisores, miembros de la VC, anclas coherentes con `/tx/{id}/proof`, estado REVOKED,
  divulgación válida y manipulada, 404.
- **No validado**: esquema JSON de Open Badges 3.0, procesamiento JSON-LD/canonicalización,
  resolvedores did:web externos (necesitan HTTPS y dominio real), wallets o verificadores de
  terceros. No se afirma conformidad con ningún estándar.
- No hay `proof` criptográfico de la VC (ver arriba).
