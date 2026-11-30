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
globalThis.localStorage = { getItem: k => almacen.get(k) ?? null, setItem: (k, v) => almacen.set(k, v) };
globalThis.setInterval = () => 0;
const llamadas = [];
globalThis.fetch = async (ruta, opciones = {}) => {
  llamadas.push([ruta, opciones.body]);
  return { ok: true, json: async () => ({ height: 1, next_nonce: 1, genesis_hash: 'a'.repeat(64), tx_id: 'ok' }) };
};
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
