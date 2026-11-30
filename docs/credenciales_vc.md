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
venv\Scripts\python.exe -m scripts.verificar_diploma diploma.json --emisor DIRECCION_DEL_EMISOR --nodo URL_DEL_NODO_DE_CONFIANZA
```

La primera orden comprueba localmente la firma, el contenido y la correspondencia con el
emisor esperado. La segunda consulta además el ID de la credencial en el nodo elegido y
contrasta la transacción de emisión. El estado de cadena depende de ese nodo. Un archivo
auténtico puede seguir circulando después de una revocación. El código de salida es 0 para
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

```powershell
venv\Scripts\python.exe -m scripts.emitir_openbadge diploma.json diploma.jwt --emisor DIRECCION_UPB --nodo http://127.0.0.1:8000 --base-publica https://credenciales.example --perfil https://credenciales.example/emisores/upb --kid https://credenciales.example/claves/rsa-01.jwk --llave RUTA_AL_PEM
```

Para uso institucional se publica el perfil y su JWK **pública** en el dominio HTTPS de la
institución. El parámetro `--kid` identifica esa llave. El visor necesita poder resolverla y
el empleador debe reconocer el perfil emisor. Si se omite `--kid`, el archivo incluye solo la
JWK pública en la cabecera, como en la muestra. Esta modalidad permite verificar la firma
de forma autónoma; la asociación de esa llave con la institución requiere confianza externa.
El nodo puede ejecutarse en una Raspberry Pi y el emisor firmar en otro equipo. La dirección
pública de estado debe ser accesible para los empleadores. Los datos académicos exportados
son título, programa, tipo y fechas; el estudiante queda identificado por su billetera.

### Resultado del ensayo de 1EdTech, 30 de noviembre de 2026

| Entrada o prueba | Resultado observado |
| --- | --- |
| [Diploma sintético firmado](conformidad_ob3/muestra.jwt) enviado a `OB30Inspector` | `VALID`, 15 comprobaciones ejecutadas, 0 errores, advertencias y excepciones. [Informe original](conformidad_ob3/informe.json). |
| Mismo JWT con el título del logro alterado y la firma original | `FATAL` en la verificación de la firma RSA. [Informe original](conformidad_ob3/informe_alterada.json). |
| Revocación | El test local confirma que la herramienta rechaza una nueva exportación tras la revocación. El JWT señala el estado mediante el tipo propio `urn:upb-chain:status`. El informe público no acredita que un visor genérico compruebe ese estado. |
| Identidad institucional, entrega y certificación formal | Pendientes. Se usaron una llave efímera, un perfil de ejemplo y una billetera sintética. El proceso formal exige acceso organizacional, emisión al destinatario indicado por 1EdTech y las pruebas de intercambio que correspondan al perfil. |

Para repetir el ensayo público desde la raíz del repositorio:

```powershell
curl.exe -F "file=@docs/conformidad_ob3/muestra.jwt;type=text/plain" "https://vc.1ed.tech/api/validate?validatorId=OB30Inspector"
```

[Especificación de Open Badges](https://standards.1edtech.org/open-badges/specifications/standards/v3p0) ·
[Verificador público](https://vc.1ed.tech/) ·
[Pruebas formales de certificación](https://certification.imsglobal.org/certification/verifiable-credentials/org.1edtech.ob.v3p0.testspec/instructions)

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
