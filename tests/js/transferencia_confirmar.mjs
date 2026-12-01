// Acciona los controles de la billetera y comprueba qué se muestra y qué se envía.
import assert from 'node:assert/strict';
import { test } from 'node:test';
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
globalThis.localStorage = {
  getItem: k => guardado.get(k) ?? null,
  setItem: (k, v) => guardado.set(k, v),
  removeItem: k => guardado.delete(k),
};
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

const borrador = [destino, '17', '2'];
const vacio = ['', '', '0'];
const campos = ['destino', 'monto', 'comision'];
const leerBorrador = () => campos.map(id => el(id).value);
function llenarBorrador() {
  el('tipo').value = 'transfer';
  campos.forEach((id, i) => { el(id).value = borrador[i]; });
}
async function importar(digito) {
  el('clave').value = 'contraseña de prueba';
  el('llave-import').value = digito.repeat(64);
  await el('btn-importar').onclick();
}
function diferirPeticion(rutaDiferida) {
  const base = globalThis.fetch;
  let iniciada, resolver;
  const peticion = new Promise(r => { iniciada = r; });
  const respuesta = new Promise(r => { resolver = r; });
  globalThis.fetch = (ruta, opciones) => {
    if (ruta !== rutaDiferida) return base(ruta, opciones);
    iniciada(opciones);
    return respuesta;
  };
  return {
    peticion,
    responder: (ok, payload, status = ok ? 200 : 422) => resolver({ ok, status, json: async () => payload }),
    restaurar: () => { globalThis.fetch = base; },
  };
}

async function enviarTransferenciaAceptada() {
  llenarBorrador();
  const post = diferirPeticion('/transactions');
  try {
    const envio = el('btn-enviar').onclick();
    const id = JSON.parse((await post.peticion).body).tx_id;
    post.responder(true, { tx_id: id, status: 'PENDING' });
    await envio;
    assert.equal(el('btn-consultar-recibo').hidden, false);
    return id;
  } finally { post.restaurar(); }
}

test('el recibo distingue pendiente, no encontrada, error de consulta y confirmación con prueba', async () => {
  await importar('1');
  const id = await enviarTransferenciaAceptada();
  const ruta = '/transactions/' + id + '/status';
  const aviso = el('recibo-estado');
  const enlaces = [];
  globalThis.document.createElement = etiqueta => ({ etiqueta });
  aviso.append = (...nodos) => enlaces.push(...nodos.filter(n => n.etiqueta === 'a'));
  async function consultar(status, cuerpo) {
    const peticion = diferirPeticion(ruta);
    try {
      const consulta = el('btn-consultar-recibo').onclick();
      await peticion.peticion;
      peticion.responder(status === 200, cuerpo, status);
      await consulta;
    } finally { peticion.restaurar(); }
  }
  await consultar(200, { tx_id: id, status: 'pending', block: null, proof_url: null });
  assert.match(aviso.textContent, /pendiente/i);
  await consultar(404, {});
  assert.match(aviso.textContent, /no se encontró/i);
  await consultar(503, {});
  assert.match(aviso.textContent, /no se pudo consultar/i);
  assert.equal(enlaces.length, 0);
  await consultar(200, { tx_id: id, status: 'confirmed', block: 7, proof_url: '/tx/' + id + '/proof' });
  assert.match(aviso.textContent, /confirmada.+bloque 7/i);
  assert.deepEqual(enlaces.map(e => e.href), ['/tx/' + id + '/proof']);
});

test('volver a la misma cuenta descarta una consulta de recibo de su sesión anterior', async () => {
  await importar('1');
  const id = await enviarTransferenciaAceptada();
  const peticion = diferirPeticion('/transactions/' + id + '/status');
  try {
    const consulta = el('btn-consultar-recibo').onclick();
    await peticion.peticion;
    await importar('2');
    await importar('1');
    peticion.responder(true, { tx_id: id, status: 'confirmed', block: 5, proof_url: '/tx/' + id + '/proof' });
    await consulta;
    assert.equal(el('btn-consultar-recibo').hidden, true);
    assert.equal(el('recibo-estado').textContent, '');
  } finally { peticion.restaurar(); }
});

test('actualizar y cancelar preservan el borrador; reemplazar lo limpia', async () => {
  await importar('2');
  const de = el('direccion').textContent;
  llenarBorrador();
  el('resultado').textContent = 'recibo anterior';
  await el('btn-refrescar').onclick();
  assert.deepEqual(leerBorrador(), borrador);
  aceptar = false;
  try { await importar('1'); } finally { aceptar = true; }
  assert.equal(el('direccion').textContent, de);
  assert.deepEqual(leerBorrador(), borrador);
  await importar('1');
  assert.notEqual(el('direccion').textContent, de);
  assert.deepEqual(leerBorrador(), vacio);
  assert.equal(el('resultado').textContent, '');
});

test('olvidar y volver a importar no recuperan el borrador', async () => {
  await importar('1');
  llenarBorrador();
  el('btn-borrar').onclick();
  assert.equal(el('direccion').textContent, '');
  const inmediatamente = leerBorrador();
  await importar('2');
  assert.deepEqual({ inmediatamente, alImportar: leerBorrador() },
    { inmediatamente: vacio, alImportar: vacio });
});

test('un recibo de la cuenta anterior no se muestra tras importar otra', async () => {
  await importar('2');
  llenarBorrador();
  const post = diferirPeticion('/transactions');
  try {
    const envio = el('btn-enviar').onclick();
    const tx = JSON.parse((await post.peticion).body);
    assert.equal(tx.sender, el('direccion').textContent);
    await importar('3');
    assert.notEqual(tx.sender, el('direccion').textContent);
    const estadoAntes = el('estado').textContent;
    post.responder(true, { tx_id: 'recibo sintético anterior' });
    await envio;
    assert.equal(el('estado').textContent, estadoAntes);
    assert.doesNotMatch(String(el('resultado').textContent), /recibo sintético anterior/u);
  } finally { post.restaurar(); }
});

test('un rechazo de la cuenta anterior no pisa Olvidar', async () => {
  await importar('1');
  llenarBorrador();
  const post = diferirPeticion('/transactions');
  try {
    const envio = el('btn-enviar').onclick();
    await post.peticion;
    el('btn-borrar').onclick();
    const estadoAntes = el('estado').textContent;
    post.responder(false, { detail: 'rechazo sintético anterior' });
    await envio;
    assert.equal(el('estado').textContent, estadoAntes);
    assert.doesNotMatch(String(el('resultado').textContent), /rechazo sintético anterior/u);
  } finally { post.restaurar(); }
});

test('Actualizar no impide mostrar un recibo para la misma cuenta', async () => {
  await importar('1');
  llenarBorrador();
  const post = diferirPeticion('/transactions');
  try {
    const envio = el('btn-enviar').onclick();
    await post.peticion;
    await el('btn-refrescar').onclick();
    post.responder(true, { tx_id: 'recibo sintético vigente' });
    await envio;
    assert.match(el('estado').textContent, /recibo sintético vigente/u);
    assert.match(el('resultado').textContent, /recibo sintético vigente/u);
  } finally { post.restaurar(); }
});

test('volver a la cuenta anterior no recupera un recibo de la sesión cerrada', async () => {
  await importar('1');
  llenarBorrador();
  const post = diferirPeticion('/transactions');
  try {
    const envio = el('btn-enviar').onclick();
    const anterior = JSON.parse((await post.peticion).body);
    await importar('2');
    await importar('1');
    assert.equal(el('direccion').textContent, anterior.sender);
    post.responder(true, { tx_id: 'recibo de sesión cerrada' });
    await envio;
    assert.doesNotMatch(el('estado').textContent, /recibo de sesión cerrada/u);
    assert.doesNotMatch(String(el('resultado').textContent), /recibo de sesión cerrada/u);
  } finally { post.restaurar(); }
});

test('la red consultada por la cuenta anterior no muestra otra confirmación', async () => {
  await importar('1');
  llenarBorrador();
  const red = diferirPeticion('/health');
  try {
    const envio = el('btn-enviar').onclick();
    await red.peticion;
    await importar('2');
    const confirmaciones = avisos.length;
    const cantidadEnviada = enviadas.length;
    const estadoAntes = el('estado').textContent;
    red.responder(true, { transfer_network_id: 'campus:pbft' });
    await envio;
    assert.equal(avisos.length, confirmaciones);
    assert.equal(enviadas.length, cantidadEnviada);
    assert.equal(el('estado').textContent, estadoAntes);
  } finally { red.restaurar(); }
});

test('la confirmación y la firma usan el borrador que se envió', async () => {
  await importar('1');
  llenarBorrador();
  const cuenta = diferirPeticion('/accounts/' + el('direccion').textContent);
  try {
    const envio = el('btn-enviar').onclick();
    await cuenta.peticion;
    el('destino').value = 'UPB' + 'E'.repeat(32);
    el('monto').value = '29';
    el('comision').value = '5';
    const cantidadEnviada = enviadas.length;
    cuenta.responder(true, { next_nonce: 7 });
    await envio;

    assert.equal(enviadas.length, cantidadEnviada + 1);
    const tx = enviadas.at(-1);
    assert.deepEqual({ destino: tx.recipient, monto: tx.payload.amount, comision: tx.fee },
      { destino, monto: 17, comision: 2 });
    for (const campo of [destino, '17 PUPB', '2 PUPB']) assert.ok(avisos.at(-1).includes(campo));
  } finally { cuenta.restaurar(); }
});

test('una firma que termina tras cambiar de cuenta no inicia un POST', async () => {
  await importar('1');
  llenarBorrador();
  const subtle = crypto.subtle;
  const firmar = subtle.sign;
  let informar, liberar;
  const firmaIniciada = new Promise(r => { informar = r; });
  const espera = new Promise(r => { liberar = r; });
  subtle.sign = async function (...args) {
    informar();
    await espera;
    return firmar.apply(this, args);
  };
  try {
    const envio = el('btn-enviar').onclick();
    await firmaIniciada;
    await importar('2');
    const cantidadEnviada = enviadas.length;
    const estadoAntes = el('estado').textContent;
    liberar();
    await envio;
    assert.equal(enviadas.length, cantidadEnviada);
    assert.equal(el('estado').textContent, estadoAntes);
  } finally { subtle.sign = firmar; }
});
