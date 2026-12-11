# Hoja de ruta — UPB-Chain

Estado revisado el 2026-11-30. Fuente de verdad para prioridades y delegación; `TAREAS.md` y
`docs/PLAN_IMPLEMENTACION.md` conservan el plan original del autor.

## Resumen

La suite completa pasó en Raspberry Pi 5 el 2026-11-30 con 823 pruebas aprobadas, un fallo
esperado y 92,20 % de cobertura. El sistema funciona en laptop y en los dos equipos del laboratorio.

- Varios nodos locales (PoW) y 4 réplicas PBFT con certificados de commit sincronizan, resuelven
  bifurcaciones y se recuperan al reiniciar (SQLite en `chain.db`); P2P con mTLS opcional.
- Firmas, génesis determinista, nonces/saldos, credenciales con emisores registrados, votación,
  máquina virtual y laboratorio de ataques están conectados y probados por la API.
- El 2026-11-30 pasaron 35 pruebas de génesis, sincronización, semilla, almacenamiento y contratos
  en cada Raspberry Pi 5. Tras la ventana de medición, las cuatro réplicas recuperaron tres pares
  cada una. Se verificaron sus bloques de alturas 1 y 2 mediante los certificados PBFT y las
  pruebas Merkle de las transacciones.

**Espíritu del proyecto:** construido desde cero, explicable en un paper, ejecutable en una RPi 5,
útil para enseñar. Las mejoras deben respetar eso.

## Seguimiento de la revisión de seguridad (2026-11-30)

- [x] **Superficies web.** Verificador público de solo lectura, espacio emisor con firma local y laboratorio en una red docente independiente. Pruebas de límites entre perfiles, búsqueda por ID y firma de emisión y revocación. Véase [despliegue](despliegue_rpi.md#superficies-web).
- [x] Reemplazo de billetera y presentación de transacciones. Las dos regresiones pasan. Las cuatro réplicas sirvieron los archivos de `06dea84` y coincidieron en el bloque certificado de altura 2.
- [x] **Billetera y códigos de evento.** «Olvidar» limpia la llave visible, cierra la sesión e informa si el borrado de la copia guardada no se pudo verificar. Ambos generadores de QR ponen el secreto en el fragmento. Las regresiones cubren el borrado fallido, operaciones pendientes, el enlace del API y el reclamo desde enlaces nuevos y anteriores.
- [x] **Transferencias: código y regresiones.** Se verifica el formato del destino y la billetera muestra destino, importe, comisión y red antes de firmar. El dominio firmado y la altura de activación se comprueban al validar y sincronizar. El historial anterior conserva sus firmas y hashes.
- [x] **Parámetros de activación de transferencias en el laboratorio.** La red académica conserva el dominio firmado `upb:pbft` desde la altura 3 y la red docente independiente usa `upb-lab-docencia:pow` desde la altura 2. Conservar estos valores al reiniciar o añadir réplicas. Véase el procedimiento para otras redes en `docs/contratos.md`.
- [x] **Dashboard.** La tabla de bloques, el QR de credenciales y los resultados de simulaciones construyen elementos del DOM y muestran texto. Las pruebas recorren las tres vistas.
- [x] **Anclaje OpenTimestamps.** Restringir calendarios y redirecciones a destinos HTTPS autorizados y verificar la prueba antes de presentar un anclaje como confirmado en Bitcoin.
  - [x] La entrega y la actualización de recibos usan las bases HTTPS de `ANCHOR_CALENDARS`. Las redirecciones deben conservar la operación y su ruta en una base autorizada. Los recibos de calendarios retirados siguen disponibles para descarga (#15).
  - [x] El kiosco y la CLI distinguen una prueba actualizada por el calendario de su verificación en Bitcoin.
  - [x] La API y la CLI comprueban el digest y la raíz Merkle contra una cabecera Bitcoin
    de confianza (#5). Se validó sin red el recibo de ejemplo de la altura 358391.
    La institución proporciona las cabeceras que acepta para los anclajes de su cadena.
- [ ] **Carga y actualización.** Acotar el trabajo concurrente de simulación y analítica, medir la latencia de confirmación bajo carga sostenida en LAN y fijar dependencias reproducibles.
  - [x] **Arnés local de latencia de confirmación.** `scripts/experiments/latencia_confirmacion.py`
    usa las rutas de admisión, minado y confirmación de un nodo PoW aislado con votos sintéticos
    firmados. Compara la mediana y el p95 con y sin consultas concurrentes de analítica.
    Con el entorno virtual activo, pruebe `python scripts/experiments/latencia_confirmacion.py --bloques 2
    --tx-por-bloque 2`. La medición PBFT en LAN se detalla a continuación.
    - [x] **Evidencia de confirmación PoW.** El arnés registra la llegada de las pruebas del lote
      antes de verificarlas. Solo informa confirmaciones si las pruebas corresponden a los votos
      enviados y el bloque cumple la prueba de trabajo.
    - [x] **Verificación por lote PoW.** El arnés comprueba el hash y la prueba de trabajo
      una vez por bloque y valida la hoja y el camino Merkle de cada voto después de leer las pruebas.
  - [x] **Arnés PBFT por HTTP en loopback.** `scripts/experiments/latencia_pbft.py` compara votos
    sintéticos en dos redes desechables de cuatro réplicas, con y sin consultas de analítica.
    Comprueba identidad, membresía y topología antes de escribir. Registra mediana y p95
    hasta observar la prueba Merkle en las cuatro réplicas y exige un certificado PBFT válido.
    Con `p2p_address_scope="private-lan"`, el manifiesto coteja las direcciones P2P
    privadas anunciadas y conserva todos los destinos HTTP en loopback.
    - [x] En dos redes desechables se certificaron 32 votos por fase en LAN, con y sin analítica (#4).
      El [informe de hardware](benchmark_hardware.md) recoge carga, duración, mediana, p95 y respuestas HTTP.
    - [x] Se repitió la carga en las dos Raspberry Pi con P2P por mTLS y 32 votos por fase.
      El [informe del ensayo #47](mediciones/2026-12-10-carga-concurrente-47.md) incluye el presupuesto
      de 2,5 s, el p95 observado y las respuestas de sobrecarga de analítica.
    - [x] El ensayo verifica la carga de analítica cuando una tanda sigue activa al llegar el siguiente voto. La prueba HTTP exige confirmación certificada de todos los votos en ambas fases (#13).
    - [x] Antes de medir, la prueba de ocho servidores reintenta las lecturas transitorias de
      `/network` dentro del plazo común de 12 segundos y exige tres pares por réplica (#25).
  - [x] **Fases PBFT por turnos.** Con `--secuencial`, el arnés de loopback espera el recambio
    de red en la terminal y comprueba la segunda fase justo antes de enviar votos. Si el
    recambio se rechaza o falla la comprobación, el informe conserva los resultados de la primera.
  - [x] **Corte y drenaje del ensayo PBFT.** Ante un corte, el ensayo deja de enviar votos y de
    iniciar consultas de analítica. Conserva el informe parcial y busca pruebas de los votos ya
    enviados hasta el plazo original o hasta agotar el drenaje desde el corte, lo que suceda
    primero. Un fallo al comprobar la red o la evidencia detiene también la observación.
  - [x] **Reintento selectivo de pruebas PBFT.** El arnés registra la hora de llegada de la primera
    prueba válida por réplica y reintenta una vez ante un 404. La confirmación aún requiere
    pruebas de las cuatro réplicas y un certificado PBFT válido.
  - [x] **Dependencias Python de Raspberry Pi OS Bookworm.** El instalador usa versiones y hashes
    fijados para ARM64 con CPython 3.11. La [guía de despliegue](despliegue_rpi.md#5-instalar-y-arrancar-las-réplicas-setup_rpish-una-vez-por-réplica)
    documenta el comando de actualización y la regeneración del archivo.

- [x] **Exportación segura (P2-4, #8).** La CLI rechaza la base de origen y sus auxiliares SQLite como destino, incluso al acceder mediante enlaces.
- [x] **Originales migrados (P2-4, #10).** La exportación conserva los archivos JSON que la migración archivó, incluidos el respaldo y las copias numeradas, incluso si el destino es un enlace a uno de ellos.
- [x] **Conservación del respaldo SQLite (P2-4, #29).** Si el operador elige una base SQLite como destino de la exportación JSON, la CLI informa del error y conserva la base para su restauración. Las exportaciones simultáneas al mismo archivo se rechazan mientras otra escritura está en curso.
- [x] **Actualización de la exportación JSON (#38).** La CLI prepara y sincroniza el nuevo contenido antes de publicar. Un error por falta de espacio conserva la exportación anterior y permite reintentar; las rutas con varios enlaces físicos actualizan el mismo archivo.
- [x] **Importación JSON con BOM (P2-4, #31).** Al migrar un historial UTF-8 con marca BOM se conserva la punta del original. Si el original es ilegible, también se admite un respaldo con esa marca.
- [x] **Restauración de exportaciones de Windows PowerShell (P2-4, #37).** El nodo admite historiales JSON en UTF-16 con marca de orden de bytes. Para guardar directamente en UTF-8, use la opción `-o archivo` del exportador.
- [x] **Compatibilidad de esquema (P2-4, #12).** Si el nodo encuentra una versión de esquema SQLite desconocida, libera la base y conserva su catálogo, sus registros y el modo del diario.
- [x] **Restauración desde SQLite (P2-4, #36).** Si el operador coloca una base ajena en el directorio de restauración, el nodo rechaza el catálogo antes de añadir tablas o cambiar el diario. Un archivo vacío permite inicializar el nodo.
- [x] **Ensayo de recuperación (P2-4).** Ejecutar `python scripts/ensayar_recuperacion.py` con el entorno virtual del proyecto. Migra una copia SQLite sintética con el esquema anterior de anclajes, recupera una foto de altura 2, avanza de 3 a 4 y restaura ambos puntos. Comprueba saldos, nonces, hashes de punta y certificados PBFT. La reversión recupera la base previa y el código actual verifica su historial completo.
  - [x] **Respaldo en caliente (#21).** `python scripts/exportar_cadena.py DATA_DIR --respaldo-sqlite DESTINO`
    guarda una copia completa, incluidos los certificados PBFT. Para restaurarla, instalarla como
    `chain.db` en un directorio vacío y abrirla con la misma configuración y `REVALIDATE_ON_START=full`.
  - [x] **Verificación aislada de un respaldo operativo (#54).** La CLI coteja el
    manifiesto y el punto de control de confianza, reproduce la cadena PBFT y
    verifica los certificados, las inclusiones Merkle y el estado de una credencial.
    Véase la [guía de verificación](verificar_respaldo_pbft.md).

**Decisión operativa pendiente.** La universidad debe definir si acepta una pausa de confirmaciones durante la caída de una Pi. Con dos réplicas por equipo, esa caída deja dos votos y el quórum exige tres. Si se exige continuidad ante la pérdida de cualquier equipo, distribuir las cuatro réplicas en cuatro equipos independientes y verificar el servicio durante una caída controlada.

## Cómo tomar un trabajo

1. Elegir un ID cuyas dependencias estén cerradas y anunciarlo (issue, chat o commit).
2. Escribir primero un test que falle y que pase por la costura (API o dos nodos).
3. Implementar, correr toda la suite, marcar la casilla aquí en el mismo commit `fix(P0-1): …`.

Flujos de trabajo y orden de dependencias:

| Flujo | Trabajos | Depende de |
| --- | --- | --- |
| A — Validez del núcleo | P0-1, P0-2, P0-3, P0-4, P0-9, P1-8 | — (va primero) |
| B — Red y sincronización | P0-5, P0-8, P2-9 | A |
| C — Credenciales | P0-6, P1-2, P1-3, P1-4 | A (en paralelo con B) |
| D — Operación y RPi | P0-7, P1-9, P1-10 | — (P0-7 es lo primero para cualquier colaborador) |
| E — Consenso PBFT | P1-1 | B |
| F — IA y seguridad | P1-5, P1-6, P1-7, P1-11 | — |
| G — Tokens y contratos | P1-12, P1-13, P2-11, P2-12 | A, P0-6 |

## P0 — Bloqueantes

- [x] **P0-1 Génesis determinista.** `block.py:create_genesis` usa `time.time()`. Génesis fijo
  (constante o `genesis.json` versionado, con la llave de autoridad UPB); rechazar peers con otro génesis.
  *Listo cuando:* dos nodos nuevos tienen el mismo hash de bloque 0.
- [x] **P0-2 Autenticación de TXs.** `transaction.py:is_valid` no verifica firmas y la TX no lleva
  llave pública. Agregar `public_key`, comprobar `address == derive(public_key)` y la firma ECDSA,
  rechazar TXs sin firma, incluir `fee` en el mensaje firmado.
  *Listo cuando:* una TX falsificada o sin firma recibe 400.
  Seguimiento: el registro rechaza los tipos sin contrato (`CREDENTIAL_VERIFY` y `SMART_CONTRACT` ya no están en el enum; ver `docs/contratos.md`).
- [x] **P0-3 Validación completa de bloques.** `chain.py:_validate_block` no revisa PoW ni TXs.
  Validar dificultad esperada, rango de timestamp, cada TX, sin TX repetidas en la cadena. Separar
  "admisión al mempool" (expira en 1 h) de "validez de consenso" (para que resincronizar no rechace
  bloques viejos). *Listo cuando:* un bloque con dificultad 0 se rechaza y la cadena se revalida al cargar.
  - [x] Auditoría: límites de consenso de tamaño (`blockchain/core/limits.py`: TX ≤ 64 KiB, bloque
    ≤ 1 MiB y ≤ 1000 TX) en validación, mempool y API (413); el minero corta el bloque para caber.
- [x] **P0-4 Dificultad adaptativa y minado sin bloquear la API.** `ProofOfWork(difficulty=4)`
  sobrescribe la dificultad del encabezado y `/blocks/mine` bloquea el event loop. Tomar la dificultad
  de `chain._calculate_difficulty()`, minar en un thread pool con un lock.
  *Listo cuando:* `/health` responde durante el minado y la dificultad tiende a ~10 s por bloque.
- [x] **P0-5 Sincronización P2P.** `node.py`: `GET_CHAIN` devuelve la petición en lugar de la cadena,
  `SYNC_REQUEST` responde altura 0, los peers anuncian `0.0.0.0`, no hay reconexión.
  `replace_chain` debe comprobar génesis y trabajo acumulado, devolver TXs huérfanas al mempool y
  llamar `on_chain_reorg`. *Listo cuando:* el nodo 2, arrancado después, alcanza al nodo 1 y se
  recupera tras una desconexión.
  - [x] Auditoría: sincronización por lotes. `GET_CHAIN` (la cadena en un solo mensaje, imposible
    pasados 10 MB) se reemplazó por `GET_HASHES` (punto de bifurcación) + `GET_BLOCKS` (lotes
    acotados por cantidad y bytes) y una sola `replace_chain`; marcos inválidos en una línea sin
    traza; se eliminó `GET /network/sync`.
  - [x] **Checkpoint en la puesta al día.** La descarga trunca el WAL al añadir más de 50
    bloques. Una interrupción conserva los bloques ya confirmados y el umbral se aplica a
    ese avance. Las puestas cortas usan el mantenimiento automático de SQLite.
- [x] **P0-6 Credenciales derivadas de la cadena.** El estado del contrato = reproducción de TXs
  `CREDENTIAL_ISSUE`/`REVOKE` confirmadas (al iniciar y en cada bloque). Verificación devuelve
  `PENDING`/`CONFIRMED` con bloque y confirmaciones; endpoint de revocación firmado; registro de
  emisores por TX de administración firmada con la llave de autoridad del génesis.
  *Listo cuando:* emitir → minar → reiniciar → verificar da VÁLIDA en ambos nodos; tras revocar, REVOCADA.
  - [x] La primera consulta HTTP del historial tras reiniciar conserva la emisión de la instantánea
    y la revocación del bloque siguiente, con los mismos eventos y alturas en modos `fast` y `full`.
  - [x] El verificador y el historial muestran la revocación pendiente de un diploma vencido.
    Tras confirmar la revocación y reiniciar el nodo, el veredicto es `REVOKED` (#27).
  - [x] La página pública y el verificador del diploma admiten vencimientos ISO 8601 con zona
    horaria. Los diplomas con fecha sin zona se siguen evaluando en hora local del nodo.
  - [x] La billetera muestra los diplomas vencidos como `EXPIRED` y conserva su descarga firmada.
    Si se confirma una revocación, muestra `REVOKED` aunque el diploma ya haya vencido.
  - [x] Si falla la consulta de credenciales, la billetera avisa que muestra la última vigencia
    consultada y conserva las descargas firmadas. Al actualizar con éxito, renueva la vigencia
    y retira el aviso. Si la lista está vacía, ofrece reintentar sin atribuirle estados anteriores.
- [x] **P0-7 Configuración de despliegue.** `setup_rpi.sh` usa `--workers 2` (dos cadenas en dos
  procesos, ambos en el puerto 8001); `.env` no se carga; `DATA_DIR`, `MINING_DIFFICULTY`,
  `LOG_LEVEL` se ignoran. Un worker por nodo, `load_dotenv`, cablear las variables, agregar
  `NODE_ADVERTISE_HOST`. *Listo cuando:* dos nodos locales usan directorios separados y un reinicio
  conserva la cadena.
- [x] **P0-8 Test de integración multinodo.** 2 (idealmente 4) nodos en puertos locales: minar en A
  y ver en B, partir y reunir la red, emitir en A y verificar en B. *Listo cuando:* corre en la suite y
  falla con el código actual.
- [x] **P0-9 Estado de cuentas.** Base para tokens y protección contra replay: saldo y `nonce` por
  dirección, montos enteros (unidad mínima; hoy `fee` es float), chequeo de saldo. Misma capa de
  "estado = reproducción de la cadena" que P0-6. *Listo cuando:* una TX repetida o sin saldo se rechaza.
  Hecho: `AccountState` en `state.py` (lo posee `Blockchain.accounts`); `nonce` firmado en toda TX
  (`nonce == confirmado + 1`, incluye credenciales); `fee` entera y quemada; `TOKEN_MINT` solo de la
  autoridad del génesis (sin cambiar `GENESIS_HASH`); un bloque con una TX sin saldo o nonce
  incorrecto se rechaza entero. API: `GET /accounts/{address}`, `POST /tokens/mint`,
  `POST /tokens/transfer`; `POST /transactions` acepta `nonce` (obligatorio si firma el cliente).
  Cadenas guardadas con TXs anteriores a P0-9 ya no validan (el `tx_id` incluye `nonce`): borrar
  `data/chain`.
  - [x] La consulta de cuenta y el cálculo del próximo nonce recorren los pendientes en su orden
    original y usan solo los remitentes y nonces necesarios para la cuenta consultada.
  - [x] **Concurrencia de la consulta de cuenta.** La lectura de saldo, altura y nonces se
    ejecuta fuera del ciclo de la API y conserva una sola vista bajo el candado de la cadena.

## P1 — Funcionalidad prevista que no funciona

- [x] **P1-1 PBFT real.** *(4 réplicas, 2 por RPi, f=1; variante textual de Castro & Liskov: el PRE-PREPARE cuenta como voto del primario; certificado de commit 2f+1 en la tabla `certificates`; ver `docs/arquitectura.md` §4; carrera PoW vs PBFT medida en un portátil en `docs/experimentos/carrera_consensos.md`)* Switch `CONSENSUS=pow|pbft`, réplicas desde configuración, mensajes
  firmados por nodo, el primario cuenta su PREPARE, VIEW-CHANGE real, commit tras 2f+1. Con 2 nodos
  f=0: usar 4 réplicas (2 por RPi o una PC de laboratorio) para tolerar 1 falla.
  - [x] La prueba multinodo de recuperación por `CERT_REPLY` aísla la descarga por lotes
    en el primario y comprueba el certificado, la vista y el siguiente bloque (#23).
- [x] **P1-2 Datos personales fuera de la cadena.** *(raíz Merkle de campos con sal en `fields_root`; divulgación selectiva; ver `docs/contratos.md`; cambio de consenso: borrar `data/chain`)* Hoy nombre y nota quedan en claro en un registro
  inmutable. En cadena solo hash con sal (o raíz Merkle de campos con sal); el estudiante revela lo
  que quiera. Paso previo a ZKP.
  - [x] La billetera comprueba el registro privado contra el compromiso de una credencial
    de la cuenta y descarga solo los campos seleccionados con sus pruebas para el kiosco (#17).
  - [x] Al compartir un campo numérico o comprobarlo en el kiosco, se conserva su tipo JSON.
    Un registro emitido con `1.0` sigue validando su compromiso original (#24).
  - [x] La billetera y el kiosco comprueban compromisos con claves Unicode según el orden
    por punto de código del emisor, tanto en nombres de campos como en objetos anidados (#32).
  - [x] El kiosco retira el archivo y los campos divulgados al iniciar otra verificación.
    Las consultas y las lecturas de archivos anteriores no modifican el resultado vigente.
  - [x] Si el ID enviado está vacío o es inválido, el kiosco anuncia el error, retira el
    resultado y los campos divulgados y vuelve a la URL general. Cancela la cámara y descarta
    las respuestas pendientes de verificación y divulgación.
- [x] **P1-3 Verificación por QR.** `GET /credentials/{id}/qr` (PNG) apuntando a una página pública
  `http` de verificación (estado, bloque, confirmaciones, emisor). `qrcode` ya está en requirements.
  - [x] La descarga del QR consulta el estado y codifica el PNG fuera del ciclo de la API.
    Conserva la URL del verificador y la descarga durante la confirmación de una emisión.
  - [x] El veredicto, el QR y el enlace público del dashboard corresponden a la credencial
    seleccionada. Al emitir otra credencial o enviar una consulta vacía, el panel retira el
    veredicto anterior y descarta las respuestas pendientes. Una consulta vacía también retira el QR y el enlace.
  - [x] En una LAN por HTTP, el kiosco verifica la inclusión y las divulgaciones con SHA-256 aun
    en navegadores que reservan Web Crypto para contextos seguros.
  - [x] Un ID válido enviado por teclado detiene el escaneo. La cámara se libera y una lectura
    o un permiso tardíos conservan la consulta manual. Un escaneo nuevo actualiza el campo,
    la URL y la prueba con el código leído.
  - [x] El kiosco distingue una credencial no encontrada de una emisión pendiente. El aviso
    sobre la prueba Merkle pendiente aparece cuando la emisión espera un bloque.
  - [x] Si falla la consulta de anclaje en Bitcoin, el kiosco lo indica y conserva el resultado
    de la prueba Merkle realizada en el navegador.
  - [x] La consulta pública JSON mantiene disponible la API mientras espera el candado de la
    cadena. El veredicto y el aviso de revocación pendiente reflejan la misma vista.
  - [x] La consulta JSON completa comparte esa vista y espera el candado fuera del ciclo de la
    API. El estado, el ID de emisión y las confirmaciones corresponden a la misma lectura.
  - [x] La página HTML del QR también consulta una vista coherente fuera del ciclo de la API.
    Salud responde mientras espera y la página conserva el aviso de revocación pendiente.
- [x] **P1-4 Revocación e historial en el dashboard.** Formularios y el guion de TAREAS 3.1
  (5 emitidas, 1 revocada).
  - [x] El espacio emisor permite buscar las credenciales cargadas por título o ID y filtrar
    por estado, incluida la revocación pendiente. Los filtros se conservan al actualizar (#16).
  - [x] Si se pierde la respuesta al emitir, el emisor puede recuperar el registro privado
    cuando el nodo reconoce la transacción firmada de esa emisión (#30).
  - [x] El listado del emisor agrupa las emisiones y revocaciones pendientes por credencial
    en una pasada y conserva el orden y la vigencia del resumen.
    Una sola vista de la cadena reúne estado, altura y movimientos pendientes. El listado espera
    el candado fuera del ciclo de la API y la ruta de salud sigue disponible.
  - [x] El detalle de bloques y la lista de transacciones pendientes muestran los campos canónicos de cada transacción como texto del DOM.
  - [x] El historial mantiene disponible la API mientras espera el candado de la cadena.
    Los datos de la credencial y los eventos corresponden a la misma vista.
- [x] **P1-5 Monitor de seguridad conectado.** Llamar `on_block`, `on_invalid_block`,
  `on_chain_reorg`, `on_unknown_peer`; aplicar (no solo alertar) el límite de 100 TX/min; alertas en
  vivo en el dashboard.
- [x] **P1-6 Detección de anomalías medible (OE-4, AUC > 0,85).** *(AUC global IF 0,964 vs heurística 0,624; sintético, semilla 7, ver `docs/evaluacion_anomalias.md`)* Generador de carga con semilla y
  ataques etiquetados; reportar precisión/recall/F1/AUC vs heurística; persistir el modelo (joblib);
  corregir la regla `hour > 23` (nunca se cumple); quitar el efecto colateral de `GET /blocks/{i}`;
  anomalías → alertas del monitor.
  - [x] **Recorrido de transacciones en analítica.** El informe calcula la distribución por tipo,
    los remitentes principales y el resumen de credenciales en una pasada por las transacciones
    de cada bloque. Conserva el orden de los empates y el contador local de verificaciones.
  - [x] **Memoria del tiempo de bloque y TPS.** El informe calcula estas métricas sin copiar
    la lista de bloques ni guardar las diferencias entre marcas temporales. Conserva el
    orden de los intervalos, la exclusión del génesis y el redondeo previo.
  - [x] **Conteos diarios de analítica.** El informe formatea la fecha local una vez por día
    y conserva el orden de las claves y los conteos cuando las marcas retroceden.
  - [x] **Concurrencia de analítica.** `GET /ai/analytics` admite un informe activo por nodo y
    responde 503 con `Retry-After: 1` mientras está ocupado. El informe se arma fuera del ciclo de
    la API con una vista coherente de bloques y emisores. La regresión comprueba que `/health`
    sigue disponible y que cancelar el cliente no libera el cupo antes de terminar.
  - [x] **Analítica del panel.** El sondeo, la consulta manual y la descarga JSON comparten un
    informe en curso en la misma página. El gráfico y sus indicadores se actualizan juntos aunque
    una lectura anterior del detector termine tarde (#26).
  - [x] **Credenciales vigentes en analítica.** El panel y la descarga cuentan las credenciales
    confirmadas que siguen vigentes al generar el informe, según las reglas del verificador.
    Las emisiones y revocaciones históricas se conservan (#33).
  - [x] **Concurrencia de entrenamiento.** `POST /ai/train` admite un ajuste por nodo y responde
    503 con `Retry-After: 1` si está ocupado. El ajuste y el guardado se ejecutan fuera del ciclo
    de la API. El nodo conserva el modelo anterior hasta guardar el nuevo y mantiene el contexto
    de las transacciones recibidas durante el ajuste. Si el cliente cancela, el trabajo conserva
    el cupo hasta terminar.
  - [x] **Ventana histórica de entrenamiento.** El ajuste cuenta los emisores y los contenidos
    repetidos al incorporar o retirar transacciones de la ventana. Conserva el orden de los empates,
    el límite inclusivo de 60 segundos y el uso exclusivo de transacciones confirmadas.
  - [x] **Memoria de analítica.** El informe libera las vistas de bloques al responder.
    Tras una reorganización, el siguiente informe refleja la rama canónica.
  - [x] **Vista de bloques para analítica.** El informe toma la marca temporal y las transacciones
    de cada bloque y conserva el registro de emisores de la misma rama.
  - [x] **Concurrencia de sincronización federada.** `POST /ai/federated/sync` difunde
    fuera del ciclo de la API. Una segunda petición recibe 503 con `Retry-After: 1`
    mientras el envío está activo, incluso si el cliente cancela. El nodo difunde
    el resumen de un ajuste nuevo después de los envíos anteriores.
  - [x] **Intervalos del detector de bloques.** La puntuación y las contribuciones del
    informe comparten un solo cálculo de media y desviación de la ventana.
  - [x] **Anomalía en el detalle del bloque.** La lectura usa la ventana de su rama hasta
    el bloque consultado. Confirmar bloques posteriores no cambia el informe y la lectura
    no registra observaciones ni genera alertas. Al reiniciar o reorganizar, el detector
    recupera su ventana sin volver a evaluar los bloques usados para restaurarla (#34).
  - [x] **Coherencia de la consulta federada.** `GET /ai/federated` calcula la referencia
    con los mismos resúmenes que devuelve y agrega sus muestras fuera del bloqueo.
- [x] **P1-7 Módulos muertos.** Integrar lo útil de `sync.py` en P0-5 y borrarlo; exponer
  `hardening.py` y `eclipse.py` en `/security/*` o eliminarlos.
  - [x] MON-003 comprueba si las alertas del monitor llegan a un archivo abierto.
    La persistencia de la salida capturada por journald requiere verificación manual (#53).
- [x] **P1-8 Almacenamiento a prueba de cortes.** Escritura atómica de `chain.json` (temporal +
  fsync + rename) y respaldo (riesgo R-2, microSD).
- [x] **P1-9 Endpoints de administración protegidos.** API key o solo-local para minar, peers,
  emisores y poda; CORS restringido.
- [x] **P1-10 Mediciones en RPi.** `scripts/bench_rpi.py` → `docs/benchmark_hardware.md` (hash rate,
  curva dificultad/tiempo, temperatura con `vcgencmd`, RAM, TPS); script de semilla de 50+ bloques;
  `pytest-cov` > 80 %. La semilla se revalidó en ambos equipos. El [informe de hardware](benchmark_hardware.md)
  recoge tres corridas controladas por Pi con los servicios detenidos y carga inicial inferior a
  0,5, además de las seis corridas de referencia.
  - [x] **Concurrencia del benchmark criptográfico.** `GET /security/crypto-benchmark` ejecuta
    una medición activa por nodo fuera del ciclo de la API. Una segunda petición recibe 503 con
    `Retry-After: 1`, incluso si el primer cliente cancela antes de que termine el cálculo.
- [x] **P1-11 Errores del simulador.** Con 50 % el reorg siempre ocurre pero se reporta
  `success=False` (usa `> 0.5`); el génesis infla el tiempo promedio de bloque.
- [x] **P1-12 Tokens y insignias para estudiantes.** TXs `TOKEN_MINT` (solo emisores, con `reason`,
  dentro del presupuesto semestral), `TOKEN_TRANSFER`, `TOKEN_REDEEM` (quema en direcciones de
  canje), `BADGE_AWARD` (intransferible), `ISSUER_BUDGET` (llave de autoridad). Formas de ganar:
  premio del docente (individual o CSV), automático al emitir credencial, código QR de un solo uso en
  eventos, recompensas del laboratorio de ataques. Sin recompensa por minado (los mineros son nodos
  de la UPB). Puntos de circuito cerrado, sin valor monetario: confirmar con el área legal de la UPB.
  Hecho: contratos `tokens` (`ISSUER_BUDGET`, `TOKEN_MINT` de emisor con `reason` y presupuesto
  por semestre del bloque, `REDEEM_ADDRESS_REGISTER`, `TOKEN_REDEEM` que quema) y `badges`
  (`BADGE_AWARD`, intransferible, una por id y dirección); lectura entre contratos con
  `ctx.view(...)` (solo lectura) y hora estimada del próximo bloque en el mempool. Semestre en hora
  de Bolivia (UTC−4) con aritmética entera. Premio del docente individual y por CSV (todo o nada).
  API: `GET /tokens/{address}`, `GET /badges/{address}`, `GET /issuers/{address}/budget`,
  `GET|POST /tokens/redeem-addresses`, `POST /tokens/budget`, `/tokens/award`, `/tokens/award/csv`,
  `/tokens/redeem`, `/badges/award`; panel de estudiante y de emisor en el dashboard.
  Nombre provisorio `PUPB` (decisión abierta). **Hecho también:** códigos QR de evento de un solo uso (`EVENT_CODE_CREATE`/`EVENT_CODE_CLAIM`,
  `POST /tokens/event-codes`, `GET /tokens/event-codes/{id}`, reclamo firmado en `/billetera`;
  `docs/contratos.md`). La altura, los cupos y la vigencia del QR reflejan la misma vista confirmada.
  Mientras la consulta espera esa vista, la ruta de salud sigue disponible (#28).
  El premio automático al emitir credencial se hizo en P2-12.
  - [x] **Reclamo QR al cambiar de cuenta (#40).** Cambiar de billetera u olvidar la llave
    cancela los reclamos que todavía no se enviaron. Las respuestas de reclamos ya enviados
    pertenecen a la sesión que los inició.
  - [x] **Consulta de una transferencia por ID (#18).** `GET /transactions/{id}/status` distingue
    un ID desconocido (404), una transferencia pendiente y una confirmada con altura y enlace a la prueba Merkle.
    Tras enviar una transferencia, la billetera permite consultar el recibo desde el aviso del envío.
    Cambiar de cuenta u olvidar la llave retira el seguimiento y descarta las respuestas anteriores.
  **Recompensas del laboratorio:** `POST /laboratorio/recompensas` (admin; el emisor firma): el estudiante corre
  `laboratorio_ataques.py --direccion`, recibe un recibo y el servidor REPITE el escenario antes de dar
  10 PUPB (`laboratorio:<escenario>`) y la insignia `lab-<escenario>`; ver `docs/laboratorio_ataques.md`.
- [x] **P1-13 Interfaz única de contratos.** `apply(state, tx) -> state` determinista (sin reloj,
  azar ni floats), reproducida en cada nodo. Credential, Token, Badge y Voting como contratos de
  referencia; los estudiantes agregan nuevos por pull request.
  Hecho: `Contract` (`validate`/`apply`/`initial_state`, `ctx` = índice, hash y timestamp del
  bloque) en `blockchain/contracts/base.py` y `ContractRegistry` (enruta por tipo, copia al
  escribir, `replay` en carga y reorg) usado por `Blockchain` en lugar de los listeners. Cuentas
  (`AccountContract`, antes `AccountState` en `core/state.py`), credenciales y `VotingContract`
  (`VOTE` = `{election_id, choice}`, un voto por dirección y elección) portados; Token y Badge
  quedan para P1-12 sobre esta interfaz. **Política única (cambio de consenso):** una TX inválida
  para cualquier contrato invalida el bloque entero (antes las de credenciales se ignoraban); el
  mempool y el minero filtran con las mismas reglas. API: `GET /contracts`,
  `GET /contracts/voting/{election_id}`. Guía: `docs/contratos.md`.

## P2 — Mejoras

- [x] **P2-1** Firma en el navegador (`@noble/secp256k1` 2.2.3 vendida): las llaves privadas no tocan el servidor; billetera web del estudiante en `GET /billetera`. Los endpoints con `private_key_hex` quedan como herramienta educativa en desuso.
  - [x] Crear o importar pide confirmación antes de reemplazar una billetera. La cuenta activa se conserva si se cancela o falla el guardado de la nueva llave.
  - [x] Cambiar u olvidar la billetera retira de inmediato los datos y enlaces del estudiante anterior. Las respuestas de una consulta anterior no pueden volver a mostrarlos.
  - [x] La billetera muestra las diez transacciones confirmadas más recientes de la cuenta, en orden de bloque y posición. Distingue entradas, salidas y operaciones a la misma cuenta, con altura, ID y monto para transferencias, emisiones y canjes.
  - [x] Si el navegador carece de Web Crypto, abrir, crear e importar muestran cómo acceder
    a la billetera con cifrado. La copia guardada y la sesión activa se conservan.
  - [x] En la misma pestaña, guardar un reemplazo u olvidar la billetera invalida una apertura
    pendiente de la copia anterior e impide que reactive esa cuenta o cambie el mensaje de estado.
  - [x] Si otra pestaña guarda un reemplazo mientras se descifra la copia anterior, la apertura
    pendiente se descarta. Una apertura nueva usa la última copia cifrada guardada.
  - [x] Cambiar u olvidar la billetera retira el borrador y el recibo del formulario de envío.
    Actualizar conserva ambos. Las operaciones de una sesión anterior no pueden abrir la
    confirmación, iniciar un envío nuevo ni volver a mostrar su respuesta.
- [x] **P2-2** Pruebas de inclusión Merkle (`GET /tx/{id}/proof`) y verificador liviano (`scripts/verificar_prueba.py`: en PoW comprueba los bits; en PBFT comprueba el certificado de commit, firmas de >= 2f+1 réplicas, y el conjunto de réplicas se toma del nodo salvo `--replicas`).
  - [x] **Reutilización del árbol Merkle.** Las consultas de prueba de una transacción y del
    anclaje de una credencial reutilizan los niveles del último bloque consultado por el nodo.
    La prueba usa el bloque canónico consultado, incluso tras una reorganización.
  - [x] **Consulta de prueba por transacción.** La búsqueda en SQLite corre fuera del ciclo
    de la API, que sigue atendiendo la ruta de salud mientras espera el índice.
- [x] **P2-3** Credenciales como W3C Verifiable Credentials / Open Badges 3.0 con `did:web` para la UPB. Alineado con (no certificado ni validado contra esquemas oficiales); VC sin `proof` propio, ancla en cadena como evidencia; ver `docs/credenciales_vc.md`.
  - [x] **Descarga de la credencial verificable.** La exportación de la VC ejecuta la lectura
    de la cadena y de SQLite fuera del ciclo de la API. La ruta de salud responde durante la espera.
  - [x] El verificador de la VC exportada informa si la revocación sigue pendiente y comprueba
    que el anclaje y las divulgaciones del mismo archivo sean válidos (#35).
- [x] **P2-4** Índice de bloques y estado en SQLite (fin de recorridos O(altura) y reescrituras completas).
  - [x] Un arranque rechazado al importar JSON libera SQLite inmediatamente y conserva el original para reintentar la recuperación (#11).
  - [x] La exportación de SQLite abre directorios con `#` y `%` en el nombre y conserva
    los caracteres Unicode al enviar el JSON por una tubería en UTF-8. Al guardar un archivo,
    el mensaje de éxito muestra con escapes los caracteres de la ruta que la consola no admite.
  - [x] **Detalle de transacción confirmada.** La consulta del índice de SQLite se ejecuta
    fuera del ciclo de la API. La ruta de salud sigue disponible durante la espera y el identificador
    consultado se coteja con la rama canónica.
  - [x] **Paginación del explorador.** La consulta descendente selecciona solo la página
    pedida antes de invertir su orden y obtiene el total de la misma lista de bloques.
  - [x] **Reorganización confirmada y checkpoint del WAL.** Si falla el checkpoint de
    mantenimiento, la API y SQLite conservan la rama ya confirmada y se publica su evento.
    Un fallo dentro de la escritura conserva la rama anterior.
  - [x] **Conteo de transacciones.** `/stats` obtiene el total confirmado, incluido el génesis,
    del índice en memoria. La altura, la punta y el conteo se leen juntos fuera del ciclo de la API.
  - [x] **Consulta de bloque por hash.** El explorador consulta SQLite fuera del ciclo de la
    API. La ruta de salud sigue disponible durante la espera y el hash se coteja con la rama canónica.
- [x] **P2-5** Dificultad por bits y elección de cadena por trabajo acumulado.
  - [x] **Dificultad en `/stats` (#41).** La altura, el hash de punta y la dificultad del
    próximo bloque se leen juntos fuera del ciclo de la API, incluso durante un reajuste PoW.
  - [x] **Consulta de trabajo en PBFT.** Cada bloque de la cadena validada aporta una unidad
    porque su dificultad es cero. El nodo obtiene el total sin recorrer el historial.
- [x] **P2-6** Conexiones persistentes con TLS mutuo y lista blanca de nodos. Hecho: una conexión larga por par y canal (`ctl`/`pbft`) con reconexión con backoff; `P2P_TLS=on` (TLS 1.3, `CERT_REQUIRED` en ambos lados, identidad = CN) con CA privada (`scripts/crear_ca.py`, `scripts/emitir_cert_nodo.py`, `security/pki.py`) y `P2P_ALLOWLIST` (en pbft, por defecto los ids de las réplicas; sin TLS solo avisa). Sin CRL. Ver `docs/arquitectura.md` §4.8 y README.
  - [x] El informe de seguridad del nodo evalúa NET-005 con la lista de pares efectiva,
    incluida la que se deriva del manifiesto PBFT (#51).
- [x] **P2-7** Dashboard en vivo por WebSocket/SSE con progreso de minado (`mine_async_friendly`).
- [x] **P2-8** Docker Compose con 4 nodos y CI en GitHub Actions.
  - [x] **Dependencias reproducibles en CI.** Las dos versiones de Python de la matriz Linux
    x86_64 instalan ruedas con versiones y hashes fijados. Cada archivo de
    `requirements/linux-x86_64-py*.txt` indica su comando de regeneración.
- [x] **P2-9** Configuración tipada (`pydantic-settings`) y app factory en lugar de globales (desbloquea P0-8).
- [x] **P2-10** Métricas Prometheus y tablero Grafana (`GET /metrics`, perfil `monitoring` de compose).
  - [x] **Conteos de alertas.** Prometheus consulta la severidad de las alertas retenidas sin
    serializar sus mensajes ni sus metadatos. La consulta de alertas conserva su límite y filtro.
- [x] **P2-11** Contratos desplegables por estudiantes: `CONTRACT_DEPLOY`/`CONTRACT_CALL` sobre una VM de
  pila hecha a mano (~500 líneas) con gas pagado en puntos de testnet. Nunca ejecutar Python del
  estudiante con `exec()`. Para Solidity, laboratorios aparte en una testnet pública (Sepolia), no
  compatibilidad EVM. Hecho: `blockchain/vm/` (VM + ensamblador `.upbasm`), contrato `vm`
  (`blockchain/contracts/programs.py`, último en `default_contracts`), `scripts/upbasm.py`,
  ejemplos en `contratos_estudiantes/`, `docs/vm.md`. Una llamada que hace REVERT o se queda sin
  gas es VÁLIDA y cobra gas (regla tipo Ethereum, ver `docs/vm.md`). Fuera de alcance: los
  laboratorios de Solidity/Sepolia, llamadas entre contratos y deploy/call desde la billetera web.
- [x] **P2-12** Canjes (entradas, impresiones, turnos de laboratorio), premios automáticos por contrato
  y votación ponderada. Hecho: `CATALOG_ITEM` + `TOKEN_REDEEM` con `item_id` (precio, stock, recibo), `AWARD_RULE` (premio automático al emitir credencial; sin presupuesto se omite el premio sin invalidar el bloque), `ELECTION_CREATE` (ventana por altura; pesos `one_per_address`, `by_badge`, saldo con foto y tope). Ver `docs/contratos.md`. Orden de contratos sin cambios.
  - [x] **Consultas de elecciones.** El listado, el resultado certificado y el recuento con votos
    pendientes usan una vista coherente de la cadena. La API sigue atendiendo salud mientras
    estas consultas esperan el candado de la cadena (#20).

  - [x] **Catálogo de canjes.** La disponibilidad y la altura reflejan la misma vista confirmada.
    El catálogo espera el candado fuera del ciclo de la API y la ruta de salud sigue disponible (#22).

## Ideas fuera de lo común

1. **Laboratorio de ataques en vivo:** un nodo malicioso real intenta doble gasto, reorg del 51 % y
   Sybil; con `CONSENSUS=pbft` el mismo ataque falla frente al tribunal.
   *Hecho: `security/attacks/laboratorio.py` + `scripts/laboratorio_ataques.py` (doble gasto, barrido de reorg medido en proceso, Sybil con/sin TLS, equivocación; ver `docs/laboratorio_ataques.md`); recompensas del laboratorio hechas en P1-12: recibo + repetición del escenario en el servidor.*
2. **Carrera de consensos:** la misma carga en PoW y PBFT, latencia/TPS/CPU lado a lado (figuras OE-2).
   *Medido en portátil y en ambas Raspberry Pi 5 con cuatro nodos por loopback (P1-1, #9).
   El [informe de hardware](benchmark_hardware.md#carrera-de-consensos-en-loopback-sobre-raspberry-pi-5-9)
   recoge confirmaciones, latencia, TX/s, CPU y convergencia por equipo y consenso.*
3. **Anclaje público:** sellar el hash de la cabeza en Bitcoin con OpenTimestamps cada N bloques.
   *Hecho (envío a calendarios; verificación con el cliente oficial): `ANCHOR_INTERVAL`/`ANCHOR_CALENDARS`, `blockchain/anchoring.py`, tabla `anchors`, `GET /anchors` y `GET /anchors/{n}.ots`. No se probó contra los calendarios reales en CI (los tests usan un transporte falso); la CLI de actualización guarda las pruebas mejoradas por el calendario; la comprobación en Bitcoin corresponde al operador. Ver `docs/arquitectura.md` §2.6.*
4. **Kiosco verificador:** QR impreso en el diploma → página móvil con estado, prueba Merkle y anclaje.
   *Hecho: `GET /kiosco` y `/kiosco/{id}` (`dashboard/static/kiosco.js`): escaneo con BarcodeDetector o ID manual, veredicto y divulgación selectiva opcional. La verificación local NO confía en la hoja, la prueba ni el hash del nodo: con el bloque completo recalcula en el navegador (WebCrypto + noble) el `tx_id`, el ID de la credencial desde la TX CREDENTIAL_ISSUE, la firma del emisor, la hoja y la raíz Merkle de todas las TXs, el hash del bloque y, en PoW, que cumple los bits de su encabezado; en PBFT verifica las firmas ECDSA de ≥ 2f+1 réplicas distintas del conjunto que informa `/consensus` (se acepta del nodo). NO verifica: que el bloque esté en la cadena canónica, la dificultad exigida por la regla de la cadena, que el emisor esté autorizado ni la revocación (se confía en el nodo); la pantalla lo dice. Paridad JS/Python probada con Node sobre bloques reales (PoW y PBFT). El kiosco muestra la altura y el estado de la prueba del calendario si hay un anclaje (idea 3).*
5. **RPi consciente de temperatura:** controlador que ajusta la dificultad según la temperatura.
   *Hecho: ajustado a freno LOCAL del minero (la dificultad es consenso y no puede depender de la temperatura): `blockchain/consensus/termico.py`, `THERMAL_THROTTLE=on|off` y umbrales, `thermal` en `/health`, gauges `upb_soc_temperature_celsius`/`upb_miner_duty`, y `bench_rpi.py --termico` para medir en la Pi (hipótesis, sin cifras aún); ver `docs/arquitectura.md` §6.1.*
6. **Detección federada de anomalías** entre nodos.
   *Hecho (apagada por defecto, no es consenso): `FEDERATED_AI=on|off`, `FEDERATED_K`; `ai/anomaly/federated.py`. Los nodos intercambian un resumen estadístico (mediana/MAD de 5 características, sin TX ni modelo; mensaje `AI_SUMMARY`) y banderas `AI_FLAG`; puntaje z robusto contra la referencia agregada además del IF local; alerta `FEDERATED_ANOMALY` cuando >= k nodos distintos marcan la misma TX o emisor en la ventana. `GET /ai/federated`, admin `POST /ai/federated/sync`; el resumen se repite cada `FEDERATED_RESYNC_BLOCKS` bloques y se envía a cada par nuevo tras el handshake. Topes de tamaño y tasa; sin TLS la identidad del par es declarada. Evaluación sintética (mejora modesta, no uniforme) en `docs/evaluacion_anomalias.md`; `scripts/evaluar_federado.py`.*
7. **Alertas explicables** con contribución por característica.
   *Hecho: oclusión por característica (mediana de entrenamiento) en `explicacion`/`resumen` de alertas ANOMALY y de `anomaly`; ver `docs/evaluacion_anomalias.md`.*
8. **Elecciones estudiantiles** sobre el tipo `VOTE` existente.
   *Hecho: título, elegibilidad por credencial, estado pending/open/closed, participación y certificación del resultado al cierre (`docs/contratos.md`); la ventana por altura y el voto ponderado ya venían de P2-12.*
9. **Arnés reproducible del paper:** `scripts/experiments/` regenera todas las tablas y figuras.
   *Hecho: `scripts/experiments/run_all.py` (`--rapido`, `--solo`, `--salida`) regenera las tablas y figuras que corren en una laptop (Merkle, curva PoW, convergencia del reajuste, anomalías, carrera PoW/PBFT) con 5 semillas; resultados y máquina en `docs/experimentos/README.md`. El [informe de hardware](benchmark_hardware.md) reúne las mediciones realizadas en las Raspberry Pi.*

## Qué ve cada usuario

- [x] **Diploma portátil (seguimiento de P2-3).** Descarga desde la billetera de la emisión
  firmada sin nota. El empleador comprueba la firma fuera del dashboard y consulta por separado
  el estado vigente. Pruebas de manipulación, desconexión y revocación en
  `tests/test_diploma_portatil.py`. [Guía de uso](credenciales_vc.md).
  - [x] La CLI consulta la vigencia del diploma en el sitio que abre el QR. El proxy devuelve
    la proyección pública de verificación, con el ID de la transacción de emisión.
  - [x] El explorador privado sirve esa misma proyección a la CLI. La prueba verifica un
    diploma firmado antes y después de la revocación a través del mismo origen (#49).
  - [x] La variante Linux con Python 3.11 de CI ejecuta las pruebas de los proxies con un
    binario Nginx explícito y servidores de prueba en loopback (#50).
  - [x] La descarga del diploma firmado consulta el índice de SQLite fuera del ciclo de la API.
    La ruta de salud sigue disponible durante la espera.
- [x] **Exportación firmada Open Badges 3.0 (P2-3).** La CLI del emisor firma con PyJWT y RS256.
  Una muestra sin nota pasó el verificador público de 1EdTech; la muestra alterada falló por firma.
  Sigue pendiente la certificación del producto. [Resultados y archivos](credenciales_vc.md).
- [x] **Publicación y revocación Open Badges (P2-3).** El perfil y las llaves públicas se
  configuran por emisor. La lista W3C firmada permite comprobar la revocación fuera del nodo.
  La plantilla HTTPS publica solo las rutas de verificación. La activación institucional requiere
  un dominio y una llave autorizados. [Guía del emisor](emisor_openbadge.md).
- [x] **Entrega del Open Badge (P2-3).** La billetera descarga el SVG con el JWT firmado
  del emisor. El empleador comprueba la revocación sobre el mismo archivo.
  - [x] Los enlaces de descarga identifican el formato y la credencial para los lectores de
    pantalla, incluso cuando dos diplomas tienen el mismo título.
  - [x] Al actualizar la billetera, el foco de teclado vuelve a la misma descarga firmada.
    Si el enlace desaparece, el foco vuelve al botón Actualizar.
  - [x] El listado del estudiante comprueba la disponibilidad de las insignias fuera del ciclo
    de la API, de modo que la ruta de salud sigue disponible mientras se consulta el disco.
- [x] **Descarga del Open Badge desde ambas Pi (P2-3).** Un solo directorio de emisión
  alimenta las réplicas de la LAN. En una cadena de laboratorio, el estudiante cambió
  de nodo y descargó el mismo SVG; el empleador detectó la revocación en ese archivo.
  - [x] La CLI local comprueba la firma y el estado de la credencial incrustada en el SVG descargado.
    Una lista de estado posterior permite detectar la revocación del diploma (#39).

| Usuario | Tras P0 | Tras P1 | Tras P2 |
| --- | --- | --- | --- |
| Estudiante | — | Billetera, saldo, insignias, credenciales, transferir, votar, QR | Usa contratos de compañeros |
| Docente / emisor | Credenciales que sobreviven reinicios y llegan a todos los nodos | Portal: premiar puntos/insignias, carga CSV | Reglas de premio como contratos |
| Empleador / público | Verificación VÁLIDA / REVOCADA / PENDIENTE con confirmaciones | Escanea el QR del diploma, sin ver notas | Verifica prueba Merkle y anclaje sin confiar en la UPB |
| Estudiante desarrollador | API confiable y red local multinodo | Explorador, testnet con faucet, SDK Python | Despliega contratos propios |
| Operador (dueño de las RPi) | Nodo de un proceso, recupera su cadena | Llave de administración, alertas | mTLS, métricas, PBFT de 4 réplicas |

## Trabajo sin las Raspberry Pi

Casi todo se desarrolla en una laptop: el nodo es Python puro. Tras P0-7, cada nodo es un proceso
con sus puertos y su directorio (PowerShell, una terminal por nodo):

```powershell
$env:NODE_ID="node_2"; $env:NODE_PORT="8011"; $env:DATA_DIR="data/node_2"; $env:PEERS="127.0.0.1:8001"
venv\Scripts\python.exe -m uvicorn api.app:app --host 127.0.0.1 --port 8010
```

Solo la red LAN real, systemd, reinicios, temperatura y las cifras de hash rate/TPS del paper
requieren las RPi. Las mediciones de P1-10 están en el [informe de hardware](benchmark_hardware.md).

## Decisiones abiertas

- ~~¿2 réplicas (solo PoW, f=0) o 4 réplicas?~~ **Decidido (P1-1): 4 réplicas, 2 por RPi (f=1).**
  Limitación aceptada: si cae un Pi caen 2 réplicas y PBFT se detiene (quedan 2 < 2f+1 = 3);
  tolerar la caída de un equipo requiere un tercer equipo.
- Nombre del token y política de presupuesto por emisor.
- Visto bueno legal de la UPB para puntos de circuito cerrado y para datos personales (P1-2).
