// Crea el QR con los controles del emisor, vuelve a abrirlo y firma un reclamo.
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import qr from '../../dashboard/static/vendor/qrcode-generator.esm.js';
if (!globalThis.crypto) globalThis.crypto = webcrypto;
const elementos = new Map();
function el(id) {
  if (!elementos.has(id)) elementos.set(id, {
    value: '', style: {}, classList: { add() {}, remove() {}, toggle() {} },
  });
  return elementos.get(id);
}
globalThis.document = { getElementById: el };
globalThis.location = new URL('https://campus.invalid/billetera');
globalThis.history = { replaceState: (_, __, ruta) => { globalThis.location = new URL(ruta, location); } };
const almacen = new Map();
globalThis.localStorage = {
  getItem: k => almacen.get(k) ?? null,
  setItem: (k, v) => almacen.set(k, v),
  removeItem: k => almacen.delete(k),
};
globalThis.confirm = () => true;
globalThis.setInterval = () => 0;
const llamadas = [];
const cuentaNueva = { height: 1, next_nonce: 1, genesis_hash: 'a'.repeat(64), tx_id: 'ok' };
const responder = (cuerpo, status = 200) => ({ ok: status === 200, status, json: async () => cuerpo });
let demora;
globalThis.fetch = async (ruta, opciones = {}) => {
  llamadas.push([ruta, opciones.body]);
  if (demora?.ruta === ruta) {
    const { iniciar, respuesta } = demora;
    demora = null;
    iniciar();
    return respuesta;
  }
  return responder(cuentaNueva);
};
function diferir(ruta) {
  let iniciar, liberar;
  const iniciada = new Promise(resolve => { iniciar = resolve; });
  const respuesta = new Promise(resolve => { liberar = resolve; });
  demora = { ruta, iniciar, respuesta };
  return { iniciada, liberar };
}
const reclamos = () => llamadas
  .filter(([ruta]) => ruta === '/transactions')
  .map(([, cuerpo]) => JSON.parse(cuerpo))
  .filter(tx => tx.type === 'EVENT_CODE_CLAIM');
async function importar(digito) {
  el('clave').value = 'prueba de evento';
  el('llave-import').value = digito.repeat(64);
  await el('btn-importar').onclick();
  return el('direccion').textContent;
}
await import('../../dashboard/static/billetera.js');
el('clave').value = 'prueba de evento';
await el('btn-crear').onclick();
for (const campo of ['ev-monto', 'ev-cupos', 'ev-vigencia']) el(campo).value = '5';
el('ev-motivo').value = 'Prueba';
await el('btn-ev-crear').onclick();
const enlace = new URL(el('ev-url').textContent);
assert.deepEqual([...enlace.searchParams.keys()], ['evento']);
const secreto = new URLSearchParams(enlace.hash.slice(1)).get('k');
assert.ok(/^[a-f0-9]{64}$/i.test(secreto));
const esperado = qr(0, 'M');
esperado.addData(enlace.href);
esperado.make();
assert.ok(el('ev-qr').innerHTML === esperado.createSvgTag({ cellSize: 6, margin: 2, scalable: true }));
globalThis.location = enlace;
await import('../../dashboard/static/billetera.js?escaneo');
assert.equal(location.hash, '');
await el('btn-abrir').onclick();
await el('btn-reclamar').onclick();
assert.equal(JSON.parse(llamadas.filter(([r]) => r === '/transactions').at(-1)[1]).type, 'EVENT_CODE_CLAIM');
assert.ok(!JSON.stringify(llamadas).includes(secreto));
// Los QR impresos con el formato anterior aún permiten reclamar.
const anterior = new URL(enlace);
anterior.hash = '';
anterior.searchParams.set('k', secreto);
globalThis.location = anterior;
const previas = llamadas.length;
await import('../../dashboard/static/billetera.js?escaneo-anterior');
assert.ok(!location.searchParams.has('k'));
await el('btn-abrir').onclick();
await el('btn-reclamar').onclick();
assert.ok(llamadas.slice(previas).some(([ruta, body]) =>
  ruta === '/transactions' && JSON.parse(body).type === 'EVENT_CODE_CLAIM'));

// Dos cuentas sin actividad tienen el mismo nonce. El cambio cancela el intento anterior.
const cuentaA = await importar('1');
const consulta = diferir('/accounts/' + cuentaA);
const antesDelCambio = reclamos().length;
const pendiente = el('btn-reclamar').onclick();
await consulta.iniciada;
const cuentaB = await importar('2');
assert.notEqual(cuentaA, cuentaB);
const mensajeDeB = el('estado').textContent;
consulta.liberar(responder(cuentaNueva));
await pendiente;
assert.equal(reclamos().length, antesDelCambio, 'Un clic en A no puede enviar un reclamo para B');
assert.equal(el('estado').textContent, mensajeDeB);
assert.equal(el('resultado').textContent, '');

await el('btn-reclamar').onclick();
assert.equal(reclamos().length, antesDelCambio + 1);
const reclamoB = reclamos().at(-1);
assert.equal(reclamoB.sender, cuentaB);
assert.equal(reclamoB.recipient, 'TOKENS_CONTRACT');
assert.equal(reclamoB.nonce, cuentaNueva.next_nonce);
assert.match(el('estado').textContent, /^Reclamo enviado:/u);

// Un POST ya iniciado conserva su firmante, aunque su respuesta llegue a otra sesión.
await importar('1');
const post = diferir('/transactions');
const enviado = el('btn-reclamar').onclick();
await post.iniciada;
assert.equal(reclamos().at(-1).sender, cuentaA);
assert.equal(reclamos().length, antesDelCambio + 2);
await importar('2');
post.liberar(responder({ tx_id: 'recibo-de-A' }));
await enviado;
assert.equal(el('direccion').textContent, cuentaB);
assert.equal(el('estado').textContent, mensajeDeB);
assert.equal(el('resultado').textContent, '');

const consultaAlOlvidar = diferir('/accounts/' + cuentaB);
const olvidado = el('btn-reclamar').onclick();
await consultaAlOlvidar.iniciada;
el('btn-borrar').onclick();
consultaAlOlvidar.liberar(responder({ detail: 'Lectura tardía' }, 503));
await olvidado;
assert.equal(reclamos().length, antesDelCambio + 2);
assert.equal(el('direccion').textContent, '');
assert.equal(el('estado').textContent, 'Llave olvidada.');
assert.equal(el('resultado').textContent, '');
assert.ok(!JSON.stringify(llamadas).includes(secreto));
