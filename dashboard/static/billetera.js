// Billetera web del estudiante (P2-1). La llave privada nunca sale del navegador.
import { buildSignedTx, kinds, signEventClaim, randomPrivateKey, normalizePrivateKey, publicKeyHex,
  addressFromPublicKey, toHex, fromHex, newEventKey } from './wallet-core.js';
import qrcode from './vendor/qrcode-generator.esm.js';
import { iniciarDivulgacion } from './billetera-divulgacion.js';

const $ = (id) => document.getElementById(id);
const divulgacion = iniciarDivulgacion($);
const CLAVE_ALMACEN = 'upb_wallet_v1';
const ITER = 210000;
const BORRADOR_INICIAL = {
  tipo: 'transfer', destino: '', monto: '', item: '', 'item-id': '', eleccion: '', opcion: '',
  dato: '', comision: '0',
};
let llave = null;      // llave privada en memoria (hex), solo mientras la página está abierta
let direccion = null;
let borrados = 0;      // invalida operaciones pendientes al olvidar la billetera
let versionApertura = 0;  // invalida descifrados al instalar u olvidar una billetera
let ultimaLecturaCuenta = 0;
let ultimaConsultaRecibo = 0;
let versionSesion = 0;  // cambia aun si luego se vuelve a la misma dirección

function estado(msg, error = false) {
  $('estado').textContent = msg;
  $('estado').style.color = error ? '#a00' : '#0a5';
}

// ── Cifrado local: PBKDF2-SHA256 -> AES-GCM ───────────────────────────────────
async function derivar(clave, sal) {
  const base = await crypto.subtle.importKey('raw', new TextEncoder().encode(clave), 'PBKDF2', false, ['deriveKey']);
  return crypto.subtle.deriveKey({ name: 'PBKDF2', salt: sal, iterations: ITER, hash: 'SHA-256' },
    base, { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
}
async function cifrar(privHex, clave) {
  const sal = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, await derivar(clave, sal), fromHex(privHex));
  return JSON.stringify({ v: 1, iter: ITER, sal: toHex(sal), iv: toHex(iv), ct: toHex(new Uint8Array(ct)) });
}
async function descifrar(texto, clave) {
  const o = JSON.parse(texto);
  const pt = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: fromHex(o.iv) },
    await derivar(clave, fromHex(o.sal)), fromHex(o.ct));
  return toHex(new Uint8Array(pt));
}
function leer() {
  try { return localStorage.getItem(CLAVE_ALMACEN); } catch { return null; }
}

async function instalarBilletera(candidata, clave, creando) {
  const inicio = borrados;
  const cifrada = await cifrar(candidata, clave);
  async function guardarYActivar() {
    if (inicio !== borrados) return;
    let anterior;
    try {
      anterior = localStorage.getItem(CLAVE_ALMACEN);
      if ((anterior !== null || llave !== null) &&
          !confirm('¿Reemplazar la billetera actual? Comprueba que tienes una copia de su llave antes de continuar.')) return;
      localStorage.setItem(CLAVE_ALMACEN, cifrada);
      if (localStorage.getItem(CLAVE_ALMACEN) !== cifrada) throw new Error();
    } catch {
      if (creando && !llave && anterior == null) {
        versionApertura++;
        llave = candidata;
        mostrarCuenta();
        estado('Billetera solo en memoria: exporta tu llave antes de cerrar esta página.', true);
        return;
      }
      throw new Error('No se pudo guardar la billetera. Comprueba el almacenamiento del navegador.');
    }
    versionApertura++;
    llave = candidata;
    $('llave-export').textContent = '';
    $('llave-export').classList.add('oculto');
    $('llave-import').value = '';
    mostrarCuenta();
    estado(creando ? 'Billetera creada y guardada cifrada. Exporta una copia de tu llave.'
                   : 'Llave importada y guardada cifrada.');
  }
  // Serializa la comprobación y la escritura entre pestañas del mismo origen.
  if (globalThis.navigator?.locks) await navigator.locks.request(CLAVE_ALMACEN, guardarYActivar);
  else await guardarYActivar();
}

// ── Sesión ────────────────────────────────────────────────────────────────────
function limpiarDatosCuenta() {
  ultimaLecturaCuenta++;
  versionSesion++;
  for (const [id, valor] of Object.entries(BORRADOR_INICIAL)) $(id).value = valor;
  $('resultado').textContent = '';
  mostrarSeguimiento(null);
  $('saldo').textContent = '-';
  $('nonce').textContent = '-';
  $('movimientos').textContent = '';
  $('movimientos-estado').textContent = '';
  $('insignias').textContent = '';
  $('credenciales').textContent = '';
  $('credenciales-estado').textContent = '';
  divulgacion?.limpiar();
}

function mostrarCuenta() {
  const nuevaDireccion = addressFromPublicKey(publicKeyHex(llave));
  if (direccion !== nuevaDireccion) limpiarDatosCuenta();
  direccion = nuevaDireccion;
  $('direccion').textContent = direccion;
  $('sec-cuenta').classList.remove('oculto');
  $('sec-tx').classList.remove('oculto');
  $('sec-emisor').classList.remove('oculto');
  actualizarCampos();
  refrescar();
}

function capturarSesionDeFirma() {
  const sesion = versionSesion;
  return { firmante: llave, remitente: direccion, vigente: () => sesion === versionSesion };
}

async function obtener(ruta) {
  const r = await fetch(ruta);
  if (!r.ok) throw new Error(`${ruta}: HTTP ${r.status}`);
  return r.json();
}

async function refrescar() {
  if (!direccion) return;
  const consultada = direccion;
  const lectura = ++ultimaLecturaCuenta;
  cargarCatalogo();
  await Promise.all([refrescarMovimientos(consultada, lectura), refrescarDatos(consultada, lectura)]);
}

async function refrescarMovimientos(consultada, lectura) {
  const lista = $('movimientos');
  const aviso = $('movimientos-estado');
  try {
    const { movements } = await obtener(`/accounts/${consultada}/movements`);
    if (lectura !== ultimaLecturaCuenta) return;
    const sentido = { incoming: 'Entrada', outgoing: 'Salida', self: 'A la misma cuenta' };
    const tipos = { TOKEN_TRANSFER: 'Transferencia', TOKEN_MINT: 'Emisión', TOKEN_REDEEM: 'Canje' };
    lista.replaceChildren(...movements.map(m => {
      const monto = m.amount === undefined ? '' : ` · ${m.amount} puntos`;
      const fila = li(`${sentido[m.direction]} · ${tipos[m.type] || m.type}${monto} · Bloque ${m.height} · ID `);
      const id = document.createElement('code');
      id.textContent = m.tx_id;
      fila.append(id);
      return fila;
    }));
    aviso.textContent = movements.length ? '' : 'Sin movimientos confirmados.';
  } catch {
    if (lectura !== ultimaLecturaCuenta) return;
    const detalle = lista.children?.length ? ' Se muestra la última consulta exitosa.' : '';
    aviso.textContent = 'No se pudieron consultar los movimientos.' + detalle + ' Usa Actualizar para reintentar.';
  }
}

async function refrescarDatos(consultada, lectura) {
  try {
    const cuenta = await obtener(`/accounts/${consultada}`);
    if (lectura !== ultimaLecturaCuenta) return;
    $('saldo').textContent = cuenta.balance;
    $('nonce').textContent = cuenta.next_nonce;
  } catch (e) {
    if (lectura !== ultimaLecturaCuenta) return;
    estado('No se pudo leer la cuenta: ' + e.message, true);
  }
  try {
    const b = await obtener(`/badges/${consultada}`);
    if (lectura !== ultimaLecturaCuenta) return;
    $('insignias').replaceChildren(...b.badges.map((x) => li(`${x.name || x.badge_id}`)));
  } catch { /* opcional */ }
  if (lectura !== ultimaLecturaCuenta) return;
  try {
    const c = await obtener(`/credentials/student/${consultada}`);
    if (lectura !== ultimaLecturaCuenta) return;
    divulgacion?.actualizarCredenciales(c.credentials);
    const lista = $('credenciales');
    const foco = document.activeElement;
    const descargaActiva = foco?.href && lista.contains(foco) ? foco.href : null;
    lista.replaceChildren(...c.credentials.map((x) => {
      const fila = li(`${x.degree || x.credential_id} (${x.status || ''}) `);
      const identificador = `ID ${x.credential_id}`;
      const referencia = x.degree ? `${x.degree} (${identificador})` : identificador;
      if (x.openbadge_available) {
        const svg = document.createElement('a');
        svg.href = `/credentials/${encodeURIComponent(x.credential_id)}/openbadge.svg`;
        svg.download = `diploma-${x.credential_id}.svg`;
        svg.textContent = 'Descargar Open Badge firmado (SVG)';
        svg.setAttribute('aria-label', `${svg.textContent}, ${referencia}`);
        fila.append(svg, ' · ');
      }
      const enlace = document.createElement('a');
      enlace.href = `/credentials/${encodeURIComponent(x.credential_id)}/diploma`;
      enlace.textContent = 'Descargar diploma firmado sin nota';
      enlace.setAttribute('aria-label', `${enlace.textContent} (JSON), ${referencia}`);
      fila.append(enlace);
      return fila;
    }));
    if (descargaActiva) {
      const descarga = Array.from(lista.querySelectorAll('a[href]'))
        .find((enlace) => enlace.href === descargaActiva);
      (descarga ?? $('btn-refrescar')).focus();
    }
    $('credenciales-estado').textContent = '';
  } catch {
    if (lectura !== ultimaLecturaCuenta) return;
    const detalle = $('credenciales').children?.length
      ? ' Los estados mostrados corresponden a la última consulta exitosa.' : '';
    $('credenciales-estado').textContent = 'No se pudo actualizar la vigencia de las credenciales.' +
      detalle + ' Usa Actualizar para volver a consultar.';
  }
}
// Catálogo (P2-12): "Canjear" rellena el formulario con el ítem; la firma sigue siendo local.
async function cargarCatalogo() {
  try {
    const c = await obtener('/catalog');
    $('catalogo').replaceChildren(...c.items.map((x) => {
      const e = li(`${x.title} · ${x.price} puntos · quedan ${x.stock} `);
      const b = document.createElement('button');
      b.textContent = 'Canjear'; b.disabled = x.stock <= 0;
      b.onclick = () => {
        $('tipo').value = 'redeem'; actualizarCampos();
        $('destino').value = x.redeem_address; $('monto').value = x.price; $('item-id').value = x.item_id;
        $('item').value = x.title;
      };
      e.append(b);
      return e;
    }));
  } catch { /* opcional */ }
  try {
    const r = await obtener('/tokens/award-rules');
    $('reglas').replaceChildren(...r.rules.map((x) =>
      li(`Credencial ${x.credential_type}: ${x.amount} puntos (${x.rule_id})`)));
  } catch { /* opcional */ }
  try {
    const v = await obtener('/elections');
    $('elecciones').replaceChildren(...v.elections.map((x) => {
      const totales = Object.entries(x.tally).map(([o, n]) => `${o}: ${n}`).join(', ');
      const estado = { pending: 'pendiente', open: 'abierta', closed: 'cerrada' }[x.status] || x.status;
      const e = li(`${x.title || x.election_id} [${x.election_id}] (${estado}, ${x.total_votes} votos, bloques ${x.start_height}-${x.end_height}, ` +
        `peso: ${x.weight_rule}) ${totales} `);
      const b = document.createElement('button');
      b.textContent = 'Votar'; b.disabled = !x.open;
      b.onclick = () => { $('tipo').value = 'vote'; actualizarCampos(); $('eleccion').value = x.election_id; };
      e.append(b);
      return e;
    }));
  } catch { /* opcional */ }
}
function li(texto) { const e = document.createElement('li'); e.textContent = texto; return e; }

function actualizarCampos() {
  const t = $('tipo').value;
  const visible = { 'l-dest': t === 'transfer' || t === 'redeem' || t === 'data',
    'l-monto': t === 'transfer' || t === 'redeem', 'l-item': t === 'redeem', 'l-itemid': t === 'redeem',
    'l-eleccion': t === 'vote', 'l-opcion': t === 'vote', 'l-dato': t === 'data' };
  for (const [id, v] of Object.entries(visible)) $(id).classList.toggle('oculto', !v);
}

function exigirCifradoLocal() {
  if (!globalThis.crypto?.subtle) {
    throw new Error('Web Crypto no está disponible para cifrar o abrir la billetera. Usa HTTPS de confianza o localhost en el equipo que ejecuta el nodo.');
  }
}

function claveIngresada() {
  const c = $('clave').value;
  if (c.length < 8) throw new Error('La contraseña debe tener al menos 8 caracteres.');
  return c;
}

async function protegido(fn) {
  try { await fn(); } catch (e) { estado(e.message || String(e), true); }
}

$('btn-crear').onclick = () => protegido(async () => {
  exigirCifradoLocal();
  const c = claveIngresada();
  await instalarBilletera(randomPrivateKey(), c, true);
});
$('btn-abrir').onclick = () => protegido(async () => {
  exigirCifradoLocal();
  const inicio = versionApertura;
  const c = claveIngresada();
  const t = leer();
  if (!t) throw new Error('No hay billetera guardada en este navegador.');
  const abierta = await descifrar(t, c).catch(() => null);
  // Otra pestaña puede cambiar la copia guardada durante el descifrado.
  if (inicio !== versionApertura || leer() !== t) return;
  if (abierta === null) throw new Error('Contraseña incorrecta o datos dañados.');
  llave = abierta;
  mostrarCuenta();
  estado('Billetera abierta.');
});
$('btn-borrar').onclick = () => {
  if (!confirm('Se borrará la llave guardada en este navegador. Sin copia de respaldo no se puede recuperar.')) return;
  borrados++;
  versionApertura++;
  llave = null; direccion = null;
  $('direccion').textContent = '';
  limpiarDatosCuenta();
  $('llave-export').textContent = '';
  $('llave-export').classList.add('oculto');
  $('llave-import').value = '';
  $('clave').value = '';
  $('ev-qr').textContent = '';
  $('ev-url').textContent = '';
  $('ev-resultado').classList.add('oculto');
  clearInterval(sondeoEvento);
  $('sec-cuenta').classList.add('oculto'); $('sec-tx').classList.add('oculto');
  $('sec-emisor').classList.add('oculto');
  try {
    localStorage.removeItem(CLAVE_ALMACEN);
    if (localStorage.getItem(CLAVE_ALMACEN) === null) {
      estado('Llave olvidada.');
      return;
    }
  } catch { /* El navegador puede bloquear el borrado o su comprobación. */ }
  estado('Sesión cerrada. No se pudo confirmar el borrado de la copia guardada en este navegador.', true);
};
$('btn-importar').onclick = () => protegido(async () => {
  exigirCifradoLocal();
  const c = claveIngresada();
  await instalarBilletera(normalizePrivateKey($('llave-import').value), c, false);
});
$('btn-exportar').onclick = () => {
  if (!llave) return estado('Abre o crea una billetera primero.', true);
  $('llave-export').textContent = llave;
  $('llave-export').classList.remove('oculto');
};
$('btn-refrescar').onclick = refrescar;
$('tipo').onchange = actualizarCampos;

function mostrarSeguimiento(id) {
  ultimaConsultaRecibo++;
  const boton = $('btn-consultar-recibo');
  boton.hidden = !id;
  boton.onclick = id ? () => consultarTransferencia(id) : null;
  $('recibo-estado').textContent = '';
}

async function consultarTransferencia(id) {
  const consulta = ++ultimaConsultaRecibo;
  const aviso = $('recibo-estado');
  aviso.textContent = 'Consultando la transferencia…';
  try {
    const r = await fetch(`/transactions/${id}/status`, { cache: 'no-store' });
    const datos = r.ok ? await r.json() : null;
    if (consulta !== ultimaConsultaRecibo) return;
    if (r.status === 404) {
      aviso.textContent = 'No se encontró la transferencia en este nodo.';
      return;
    }
    if (!r.ok || datos.tx_id !== id) throw new Error();
    if (datos.status === 'pending') {
      aviso.textContent = 'Pendiente de confirmación.';
      return;
    }
    const prueba = `/tx/${id}/proof`;
    if (datos.status !== 'confirmed' || !Number.isSafeInteger(datos.block) || datos.block < 0 ||
        datos.proof_url !== prueba) throw new Error();
    aviso.textContent = `Transferencia confirmada en el bloque ${datos.block}. `;
    const enlace = document.createElement('a');
    enlace.href = prueba;
    enlace.textContent = 'Ver prueba de inclusión';
    aviso.append(enlace);
  } catch {
    if (consulta === ultimaConsultaRecibo) aviso.textContent = 'No se pudo consultar la transferencia. Vuelve a intentarlo.';
  }
}

$('btn-enviar').onclick = async () => {
  const { firmante, remitente, vigente } = capturarSesionDeFirma();
  try {
    if (!firmante) throw new Error('Abre o crea una billetera primero.');
    const borrador = Object.fromEntries(Object.keys(BORRADOR_INICIAL).map((id) => [id, $(id).value]));
    const cuenta = await obtener(`/accounts/${remitente}`);
    if (!vigente()) return;
    const entero = (id) => {
      const n = Number(borrador[id]);
      if (!Number.isSafeInteger(n)) throw new Error('El valor debe ser un entero.');
      return n;
    };
    let campos;
    const fee = entero('comision');
    switch (borrador.tipo) {
      case 'transfer': {
        const destino = borrador.destino.trim(), monto = entero('monto');
        const red = (await obtener('/health')).transfer_network_id;
        if (!vigente()) return;
        campos = kinds.transfer(destino, monto, red);
        if (!confirm(`¿Firmar esta transferencia?\nRed: ${red}\nDestino: ${destino}\nMonto: ${monto} PUPB\nComisión: ${fee} PUPB`)) return;
        break;
      }
      case 'redeem':
        campos = kinds.redeem(borrador.destino.trim(), entero('monto'), borrador.item.trim(), borrador['item-id'].trim());
        break;
      case 'vote': campos = kinds.vote(borrador.eleccion.trim(), borrador.opcion.trim()); break;
      default: campos = kinds.data(borrador.destino.trim(), { dato: borrador.dato });
    }
    const tx = await buildSignedTx(firmante, { ...campos, nonce: cuenta.next_nonce, fee });
    if (!vigente()) return;
    const r = await fetch('/transactions', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(tx) });
    const cuerpo = await r.json().catch(() => ({}));
    if (!vigente()) return;
    $('resultado').textContent = JSON.stringify(cuerpo, null, 2);
    mostrarSeguimiento(r.ok && borrador.tipo === 'transfer' && cuerpo.tx_id === tx.tx_id ? tx.tx_id : null);
    if (!r.ok) throw new Error(cuerpo.detail || `Error HTTP ${r.status}`);
    estado('Transacción enviada: ' + cuerpo.tx_id);
    refrescar();
  } catch (e) {
    if (vigente()) estado(e.message || String(e), true);
  }
};

// El navegador conserva el fragmento en el cliente. Se aceptan también los QR ya impresos.
const params = new URLSearchParams(location.search);
const eventoId = params.get('evento');
const eventoLlave = new URLSearchParams((location.hash || '').slice(1)).get('k') || params.get('k');
if (eventoId && eventoLlave) {
  try { history.replaceState(null, '', location.pathname + '?evento=' + encodeURIComponent(eventoId)); } catch { /* sin historial */ }
  $('sec-evento').classList.remove('oculto');
  obtener('/tokens/event-codes/' + encodeURIComponent(eventoId)).then((c) => {
    $('evento-info').textContent = `${c.reason}: ${c.amount} puntos por persona · ` +
      `quedan ${c.claims_left} de ${c.max_claims} · vence en el bloque ${c.expires_height} (${c.status}).`;
  }).catch(() => { $('evento-info').textContent = 'No se encontró el código (¿aún sin confirmar?).'; });
}
$('btn-reclamar').onclick = async () => {
  const { firmante, remitente, vigente } = capturarSesionDeFirma();
  try {
    if (!eventoId || !eventoLlave) throw new Error('Abre el enlace del QR del evento.');
    if (!firmante) throw new Error('Abre o crea tu billetera primero (el reclamo se firma con tu dirección).');
    const cuenta = await obtener(`/accounts/${remitente}`);
    if (!vigente()) return;
    const c = await obtener('/tokens/event-codes/' + encodeURIComponent(eventoId));
    if (!vigente()) return;
    const claimSig = await signEventClaim(normalizePrivateKey(eventoLlave), c.genesis_hash, eventoId, remitente);
    if (!vigente()) return;
    const tx = await buildSignedTx(firmante, { ...kinds.eventClaim(eventoId, claimSig), nonce: cuenta.next_nonce });
    if (!vigente()) return;
    const r = await fetch('/transactions', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(tx) });
    const cuerpo = await r.json().catch(() => ({}));
    if (!vigente()) return;
    $('resultado').textContent = JSON.stringify(cuerpo, null, 2);
    if (!r.ok) throw new Error(cuerpo.detail || `Error HTTP ${r.status}`);
    estado('Reclamo enviado: ' + cuerpo.tx_id);
    refrescar();
  } catch (e) {
    if (vigente()) estado(e.message || String(e), true);
  }
};

// ── Panel del emisor (P1-12): código de evento firmado en el navegador ───────────
let sondeoEvento = null;
// Altura de la cadena (el catálogo la incluye); sirve para fijar el vencimiento del código.
async function alturaYNonce() {
  const cuenta = await obtener(`/accounts/${direccion}`);
  return { nonce: cuenta.next_nonce, altura: (await obtener('/catalog')).height };
}
function dibujarQr(texto) {
  const q = qrcode(0, 'M');      // tipo automático, corrección media
  q.addData(texto);
  q.make();
  $('ev-qr').innerHTML = q.createSvgTag({ cellSize: 6, margin: 2, scalable: true });
}
async function sondearEvento(codeId) {
  clearInterval(sondeoEvento);
  const leerEstado = async () => {
    try {
      const c = await obtener('/tokens/event-codes/' + encodeURIComponent(codeId));
      $('ev-estado').textContent = `Reclamos: ${c.claims_used}/${c.max_claims} · ${c.amount} puntos c/u · ` +
        `vence en el bloque ${c.expires_height} (altura ${c.height}) · ${c.status}`;
    } catch { $('ev-estado').textContent = 'Pendiente de confirmación (hay que minar un bloque)…'; }
  };
  await leerEstado();
  sondeoEvento = setInterval(leerEstado, 5000);
}
$('btn-ev-crear').onclick = () => protegido(async () => {
  const inicio = borrados;
  if (!llave) throw new Error('Abre o crea tu billetera de emisor primero.');
  const entero = (id) => {
    const n = Number($(id).value);
    if (!Number.isSafeInteger(n) || n <= 0) throw new Error('Monto, cupos y vigencia deben ser enteros positivos.');
    return n;
  };
  const monto = entero('ev-monto'), cupos = entero('ev-cupos'), vigencia = entero('ev-vigencia');
  const motivo = $('ev-motivo').value.trim();
  if (!motivo) throw new Error('Escribe el motivo del evento.');
  const codeId = 'EV-' + toHex(crypto.getRandomValues(new Uint8Array(4)));
  const clave = newEventKey();
  const { nonce, altura } = await alturaYNonce();
  const tx = await buildSignedTx(llave, { ...kinds.eventCreate(codeId, clave.pub, monto, cupos, altura + vigencia, motivo),
    nonce });
  const r = await fetch('/transactions', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(tx) });
  const cuerpo = await r.json().catch(() => ({}));
  $('resultado').textContent = JSON.stringify(cuerpo, null, 2);
  if (!r.ok) throw new Error(cuerpo.detail || `Error HTTP ${r.status}`);
  if (inicio !== borrados) return;
  const url = `${location.origin}/billetera?evento=${encodeURIComponent(codeId)}#k=${clave.priv}`;
  $('ev-titulo').textContent = `${motivo} (${codeId})`;
  $('ev-url').textContent = url;
  dibujarQr(url);
  $('ev-resultado').classList.remove('oculto');
  estado('Código creado: ' + cuerpo.tx_id + '. La llave del evento solo está en este QR.');
  sondearEvento(codeId);
  refrescar();
});
$('btn-ev-imprimir').onclick = () => {
  document.body.classList.add('imprimiendo');
  window.addEventListener('afterprint', () => document.body.classList.remove('imprimiendo'), { once: true });
  window.print();
};
actualizarCampos();
if (!leer()) estado('No hay billetera guardada: crea una o importa tu llave.');
