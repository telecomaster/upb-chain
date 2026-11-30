// Acciona los controles de la billetera y comprueba qué se muestra y qué se envía.
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
if (!globalThis.crypto) globalThis.crypto = webcrypto;
const controles = new Map();
function el(id) {
  if (!controles.has(id)) controles.set(id, {
    value: '', style: {}, classList: { add() {}, remove() {}, toggle() {} },
  });
  return controles.get(id);
}
globalThis.document = { getElementById: el };
globalThis.location = { search: '' };
const guardado = new Map();
globalThis.localStorage = { getItem: k => guardado.get(k) ?? null, setItem: (k, v) => guardado.set(k, v) };
const enviadas = [], avisos = [];
let aceptar = false;
globalThis.confirm = mensaje => { avisos.push(mensaje); return aceptar; };
globalThis.fetch = async (ruta, opciones) => {
  if (ruta === '/transactions') enviadas.push(JSON.parse(opciones.body));
  return { ok: true, json: async () => ({ transfer_network_id: 'campus:pbft', next_nonce: 1 }) };
};
await import('../../dashboard/static/billetera.js');
el('clave').value = 'contraseña de prueba';
await el('btn-crear').onclick();
el('tipo').value = 'transfer';
el('monto').value = '17';
el('comision').value = '2';
el('destino').value = 'malformada';
await el('btn-enviar').onclick();
assert.equal(avisos.length, 0);
assert.equal(enviadas.length, 0);
const destino = 'UPB' + 'F'.repeat(32);
el('destino').value = destino;
await el('btn-enviar').onclick();
assert.equal(enviadas.length, 0);
for (const campo of [destino, 'campus:pbft', '17 PUPB', '2 PUPB']) assert.ok(avisos[0].includes(campo));
aceptar = true;
await el('btn-enviar').onclick();
assert.equal(enviadas.length, 1);
assert.equal(enviadas[0].recipient, destino);
assert.deepEqual(enviadas[0].payload, { amount: 17, network_id: 'campus:pbft' });
assert.equal(enviadas[0].fee, 2);
assert.ok(enviadas[0].signature);
