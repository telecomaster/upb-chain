// Acciona la billetera real y controla el orden de las respuestas del nodo.
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { test } from 'node:test';
import { addressFromPublicKey, publicKeyHex } from '../../dashboard/static/wallet-core.js';

if (!globalThis.crypto) globalThis.crypto = webcrypto;

const llaves = ['1'.repeat(64), '2'.repeat(64)];
const direcciones = llaves.map(llave => addressFromPublicKey(publicKeyHex(llave)));
const ruta = cuenta => '/credentials/student/' + direcciones[cuenta];
const ids = ['a'.repeat(32), 'b'.repeat(32)];
const descargar = id => [
  '/credentials/' + id + '/openbadge.svg',
  '/credentials/' + id + '/diploma',
];
const credencial = id => ({
  credentials: [{ credential_id: id, degree: 'Título sintético', status: 'CONFIRMED', openbadge_available: true }],
});
const respuesta = valor => ({ ok: true, json: async () => valor });
const completarRespuestas = () => new Promise(resolve => setImmediate(resolve));

function elemento() {
  return {
    value: '', texto: '', style: {}, children: [],
    get textContent() { return this.texto; },
    set textContent(texto) {
      this.texto = String(texto);
      this.children = [];
    },
    classList: { add() {}, remove() {}, toggle() {} },
    replaceChildren(...children) { this.children = children; },
    append(...children) { this.children.push(...children); },
  };
}

async function preparar(caso) {
  const elementos = new Map();
  function campo(id) {
    if (!elementos.has(id)) elementos.set(id, elemento());
    return elementos.get(id);
  }
  const peticionesDiferidas = new Map();
  const datos = new Map();
  globalThis.document = { getElementById: campo, createElement: elemento };
  globalThis.location = { search: '' };
  globalThis.confirm = () => true;
  globalThis.localStorage = {
    getItem: k => datos.get(k) ?? null,
    setItem: (k, v) => datos.set(k, v),
    removeItem: k => datos.delete(k),
  };
  globalThis.fetch = async url => {
    const diferida = peticionesDiferidas.get(url);
    if (diferida) {
      peticionesDiferidas.delete(url);
      diferida.iniciada();
      return diferida.respuesta;
    }
    const cuenta = direcciones.findIndex(direccion => url.endsWith(direccion));
    if (url.startsWith('/credentials/student/')) return respuesta(credencial(ids[cuenta]));
    if (url.startsWith('/accounts/')) return respuesta({ balance: cuenta + 1, next_nonce: cuenta + 2 });
    if (url.startsWith('/badges/')) return respuesta({ badges: [{ name: 'Insignia ' + cuenta }] });
    return respuesta({ items: [], rules: [], elections: [] });
  };

  await import('../../dashboard/static/billetera.js?' + caso);
  const pulsar = id => campo(id).onclick();
  async function importar(cuenta) {
    campo('clave').value = 'contraseña de prueba';
    campo('llave-import').value = llaves[cuenta];
    await pulsar('btn-importar');
    await completarRespuestas();
    assert.equal(campo('direccion').textContent, direcciones[cuenta]);
  }
  function detener(url) {
    let enviar;
    let iniciada;
    const respuestaPendiente = new Promise(resolve => { enviar = resolve; });
    const iniciadaPendiente = new Promise(resolve => { iniciada = resolve; });
    peticionesDiferidas.set(url, { respuesta: respuestaPendiente, iniciada });
    return {
      iniciada: iniciadaPendiente,
      responder: enviar,
    };
  }
  function detenerCredenciales(cuenta) {
    const pendiente = detener(ruta(cuenta));
    return { iniciada: pendiente.iniciada, responder: id => pendiente.responder(respuesta(credencial(id))) };
  }
  function enlaces() {
    return campo('credenciales').children.flatMap(fila =>
      fila.children.filter(hijo => hijo.href).map(hijo => hijo.href));
  }

  await importar(0);
  assert.deepEqual(enlaces(), descargar(ids[0]));
  return { campo, importar, pulsar, detener, detenerCredenciales, enlaces };
}

test('al importar otra cuenta desaparecen los enlaces anteriores durante la carga', async () => {
  const { importar, detenerCredenciales, enlaces } = await preparar('importar');
  const nueva = detenerCredenciales(1);
  await importar(1);
  await nueva.iniciada;
  assert.deepEqual(enlaces(), []);
  nueva.responder(ids[1]);
  await completarRespuestas();
  assert.deepEqual(enlaces(), descargar(ids[1]));
});

test('una respuesta de la cuenta anterior no reemplaza los enlaces de la cuenta actual', async () => {
  const { importar, pulsar, detenerCredenciales, enlaces } = await preparar('reemplazar');
  const anterior = detenerCredenciales(0);
  const actualizacion = pulsar('btn-refrescar');
  await anterior.iniciada;
  await importar(1);
  assert.deepEqual(enlaces(), descargar(ids[1]));
  anterior.responder(ids[0]);
  await actualizacion;
  assert.deepEqual(enlaces(), descargar(ids[1]));
});

test('olvidar quita los enlaces y una respuesta tardía no los restaura', async () => {
  const { campo, pulsar, detenerCredenciales, enlaces } = await preparar('olvidar');
  const anterior = detenerCredenciales(0);
  const actualizacion = pulsar('btn-refrescar');
  await anterior.iniciada;
  pulsar('btn-borrar');
  assert.equal(campo('direccion').textContent, '');
  assert.equal(campo('saldo').textContent, '-');
  assert.equal(campo('nonce').textContent, '-');
  assert.equal(campo('insignias').children.length, 0);
  assert.deepEqual(enlaces(), []);
  anterior.responder(ids[0]);
  await actualizacion;
  assert.deepEqual(enlaces(), []);
});

test('una actualización anterior no reemplaza enlaces más recientes de la misma cuenta', async () => {
  const { pulsar, detenerCredenciales, enlaces } = await preparar('actualizar');
  const anterior = detenerCredenciales(0);
  const primera = pulsar('btn-refrescar');
  await anterior.iniciada;
  const nueva = detenerCredenciales(0);
  const segunda = pulsar('btn-refrescar');
  await nueva.iniciada;
  const reciente = 'c'.repeat(32);
  nueva.responder(reciente);
  await segunda;
  assert.deepEqual(enlaces(), descargar(reciente));
  anterior.responder(ids[0]);
  await primera;
  assert.deepEqual(enlaces(), descargar(reciente));
});

test('un error tardío al leer otra cuenta no altera el estado de la billetera abierta', async () => {
  const { campo, importar, pulsar, detener, enlaces } = await preparar('error');
  const anterior = detener('/accounts/' + direcciones[0]);
  const actualizacion = pulsar('btn-refrescar');
  await anterior.iniciada;
  await importar(1);
  const estado = campo('estado').textContent;
  anterior.responder({ ok: false, status: 503 });
  await actualizacion;
  assert.equal(campo('estado').textContent, estado);
  assert.equal(campo('saldo').textContent, '2');
  assert.deepEqual(enlaces(), descargar(ids[1]));
});
