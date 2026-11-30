// Acciona los controles reales con almacenamiento y confirmación controlados.
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';

if (!globalThis.crypto) globalThis.crypto = webcrypto;
const elementos = new Map();
function elemento(id) {
  if (!elementos.has(id)) elementos.set(id, {
    value: '', textContent: '', style: {}, classList: { add() {}, remove() {}, toggle() {} },
  });
  return elementos.get(id);
}
globalThis.document = { getElementById: elemento };
globalThis.location = { search: '' };
globalThis.fetch = async () => ({ ok: true, json: async () => ({}) });
let aceptar = false, preguntas = 0, fallo = '';
globalThis.confirm = () => { preguntas++; return aceptar; };
const datos = new Map();
globalThis.localStorage = {
  getItem: k => datos.get(k) ?? null,
  setItem(k, v) {
    if (fallo === 'cuota') throw new Error('Sin espacio');
    if (fallo !== 'sin escritura') datos.set(k, v);
  },
};
await import('../../dashboard/static/billetera.js');
elemento('clave').value = 'contraseña de prueba';
const click = id => elemento(id).onclick();
await click('btn-crear');
const original = datos.get('upb_wallet_v1');
assert.ok(original);
const cuenta = elemento('direccion').textContent;
assert.ok(cuenta);
const importada = '1'.repeat(64);
elemento('llave-import').value = importada;
for (const control of ['btn-crear', 'btn-importar']) {
  await click(control);
  assert.equal(datos.get('upb_wallet_v1') === original, true, control);
  assert.equal(elemento('direccion').textContent, cuenta);
}
assert.equal(preguntas, 2);
aceptar = true;
for (fallo of ['cuota', 'sin escritura']) {
  for (const control of ['btn-crear', 'btn-importar']) {
    await click(control);
    assert.equal(elemento('direccion').textContent, cuenta);
    assert.equal(datos.get('upb_wallet_v1') === original, true);
    assert.match(elemento('estado').textContent, /no se pudo guardar/i);
  }
}
fallo = '';
elemento('llave-import').value = importada;
await click('btn-importar');
assert.notEqual(elemento('direccion').textContent, cuenta);
const nuevaCuenta = elemento('direccion').textContent;
await click('btn-abrir');
assert.equal(elemento('direccion').textContent, nuevaCuenta);
await click('btn-exportar');
assert.equal(elemento('llave-export').textContent === importada, true);
