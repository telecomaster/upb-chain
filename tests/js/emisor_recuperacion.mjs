import assert from 'node:assert/strict';
import { test } from 'node:test';
import { addressFromPublicKey, publicKeyHex, txId } from '../../dashboard/static/wallet-core.js';
import { prepararEmision } from '../../dashboard/static/emisor-workspace.js';

const llave = '3'.repeat(64);
const emisor = addressFromPublicKey(publicKeyHex(llave));
const valores = {
  holder: 'Titular sintético para recuperación',
  recipient: addressFromPublicKey(publicKeyHex('4'.repeat(64))),
  kind: 'DEGREE',
  date: '2026-11-30',
  degree: 'Título de prueba',
  program: 'Programa de prueba',
};
const id = prepararEmision(emisor, valores).record.credential_id;
const rutaHistorial = '/credentials/' + id + '/history';

function elemento() {
  return {
    eventos: {},
    children: [],
    dataset: {},
    value: '',
    elements: { date: {} },
    addEventListener(nombre, accion) { this.eventos[nombre] = accion; },
    replaceChildren(...hijos) { this.children = hijos; },
    append(...hijos) { this.children.push(...hijos); },
    setAttribute() {},
    removeAttribute() {},
    reset() {},
    focus() {},
  };
}

function respuesta(data, status = 200) {
  return { ok: status === 200, status, json: async () => data };
}

async function abrirEmision(escenario, historial, responderEnvio = () => { throw new TypeError('Respuesta perdida'); }) {
  const controles = new Map();
  const el = nombre => {
    if (!controles.has(nombre)) controles.set(nombre, elemento());
    return controles.get(nombre);
  };
  const envios = [];
  const consultas = [];
  let nonce = 1;
  globalThis.document = {
    createElement: elemento, body: elemento(), querySelectorAll: () => [],
    getElementById: nombre => el(nombre.replace(/^issuer-/, '')),
  };
  globalThis.window = { addEventListener() {} };
  globalThis.FormData = class {
    [Symbol.iterator]() { return Object.entries(valores)[Symbol.iterator](); }
  };
  globalThis.fetch = async (ruta, opciones) => {
    if (ruta === '/issuers/' + emisor + '/budget') return respuesta({ is_issuer: true });
    if (ruta === '/credentials/issuer/' + emisor) return respuesta({ credentials: [] });
    if (ruta === '/accounts/' + emisor) return respuesta({ next_nonce: nonce });
    if (ruta === '/transactions') {
      assert.ok(!opciones.body.includes(llave));
      assert.ok(!opciones.body.includes(valores.holder));
      const transaccion = JSON.parse(opciones.body);
      assert.equal(transaccion.tx_id, txId(transaccion));
      assert.deepEqual(Object.keys(transaccion.payload).sort(),
        ['credential_type', 'degree', 'fields_root', 'issue_date', 'program']);
      envios.push(transaccion);
      return responderEnvio(transaccion, envios.length);
    }
    if (ruta === rutaHistorial) {
      consultas.push(ruta);
      return historial(...envios);
    }
    assert.fail('Ruta inesperada: ' + ruta);
  };
  el('private-record').hidden = true;
  el('key').value = llave;
  await import('../../dashboard/static/emisor-workspace.js?' + escenario);
  const disparar = (nombre, evento) => el(nombre).eventos[evento]({ preventDefault() {} });
  disparar('unlock', 'submit');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(el('address').textContent, emisor);
  disparar('new', 'click');
  disparar('issue', 'submit');
  assert.equal(el('review').hidden, false);
  return { el, confirmar: () => disparar('issue-confirm', 'click'), envios, consultas,
    avanzarNonce() { nonce++; } };
}

function emisionRegistrada(tx, bloque = null, cambios = {}) {
  return respuesta({
    credential_id: id, tx_id: tx.tx_id, fields_root: bloque === null ? null : tx.payload.fields_root,
    issuer_address: emisor,
    block_index: bloque, status: bloque === null ? 'PENDING' : 'CONFIRMED', ...cambios,
  });
}

for (const bloque of [null, 3]) {
  test('recupera el registro de la emisión ' + (bloque === null ? 'pendiente' : 'confirmada'), async () => {
    const { el, confirmar, envios, consultas } = await abrirEmision('bloque-' + bloque,
      tx => emisionRegistrada(tx, bloque));
    await confirmar();
    assert.equal(el('private-record').hidden, false);
    assert.match(el('submitted-id').textContent, new RegExp(id));
    assert.equal(el('review').hidden, true);
    assert.equal(envios.length, 1);
    assert.deepEqual(consultas, [rutaHistorial]);
  });
}

for (const [nombre, estado] of [
  ['otra transacción', tx => emisionRegistrada(tx, null, { tx_id: 'a'.repeat(64) })],
  ['otra raíz', tx => emisionRegistrada(tx, 3, { fields_root: 'b'.repeat(64) })],
  ['servicio inaccesible', () => respuesta({}, 503)],
]) {
  test('conserva el borrador y espera ante ' + nombre, async () => {
    let historial = estado;
    const { el, confirmar, envios } = await abrirEmision(nombre, tx => historial(tx));
    await confirmar();
    assert.equal(el('private-record').hidden, true);
    assert.equal(el('review').hidden, false);
    await confirmar();
    assert.equal(el('private-record').hidden, true);
    assert.equal(envios.length, 1);
    historial = tx => emisionRegistrada(tx);
    await confirmar();
    assert.equal(el('private-record').hidden, false);
    assert.equal(envios.length, 1);
  });
}

test('un historial todavía ausente permite reenviar solo la misma transacción', async () => {
  const { el, confirmar, envios, consultas } = await abrirEmision('ausente',
    () => respuesta({}, 404), (tx, intento) => {
      if (intento === 1) throw new TypeError('Respuesta perdida');
      return respuesta({ tx_id: tx.tx_id, status: 'pending' });
    });
  await confirmar();
  assert.equal(el('private-record').hidden, true);
  assert.equal(el('review').hidden, false);
  assert.equal(envios.length, 1);
  await confirmar();
  assert.equal(el('private-record').hidden, false);
  assert.equal(envios.length, 2);
  assert.deepEqual(envios[1], envios[0]);
  assert.deepEqual(consultas, [rutaHistorial, rutaHistorial]);
});

for (const recuperaPrimera of [true, false]) {
  test('al cambiar el nonce, recupera la emisión ' + (recuperaPrimera ? 'original' : 'del reintento'), async () => {
    const { el, confirmar, envios, avanzarNonce } = await abrirEmision('nonce-' + recuperaPrimera,
      (primera, segunda) => {
        if (!segunda) return respuesta({}, 404);
        return recuperaPrimera ? emisionRegistrada(primera) : emisionRegistrada(segunda, 3);
      },
      (_, intentos) => {
        if (intentos === 2 && recuperaPrimera) return respuesta({ detail: 'Credencial ya existe' }, 400);
        throw new TypeError('Respuesta perdida');
      });
    await confirmar();
    assert.equal(el('private-record').hidden, true);
    avanzarNonce();
    await confirmar();
    assert.equal(envios.length, 2);
    assert.notEqual(envios[1].tx_id, envios[0].tx_id);
    assert.equal(envios[1].nonce, envios[0].nonce + 1);
    assert.deepEqual(envios[1].payload, envios[0].payload);
    assert.equal(el('private-record').hidden, false);
    assert.match(el('submitted-id').textContent, new RegExp(id));
  });
}

test('consulta el historial y renueva una firma rechazada sin cambiar el borrador', async () => {
  const { el, confirmar, envios, consultas } = await abrirEmision('firma-vencida',
    () => respuesta({}, 404), (tx, intentos) => {
      if (intentos === 1) throw new TypeError('Respuesta perdida');
      if (intentos === 2) return respuesta({ detail: 'Firma rechazada por antigüedad' }, 400);
      assert.equal(consultas.length, 4);
      return respuesta({ tx_id: tx.tx_id, status: 'pending' });
    });
  await confirmar();
  const reloj = Date.now;
  Date.now = () => reloj() + 3601 * 1000;
  try {
    await confirmar();
    assert.equal(el('private-record').hidden, true);
    assert.deepEqual(envios[1], envios[0]);
    await confirmar();
    assert.equal(el('private-record').hidden, false);
    assert.equal(envios.length, 3);
    assert.equal(envios[2].nonce, envios[0].nonce);
    assert.notEqual(envios[2].tx_id, envios[0].tx_id);
    assert.ok(envios[2].timestamp > envios[0].timestamp + 3600);
    assert.deepEqual(envios[2].payload, envios[0].payload);
  } finally {
    Date.now = reloj;
  }
});
