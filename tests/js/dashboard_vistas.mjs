// Ejecuta las acciones del panel con respuestas de API y un DOM que rechaza escrituras de HTML.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { test } from 'node:test';

class Elemento {
  children = [];
  style = {};
  #texto = '';

  constructor(tagName) { this.tagName = tagName; }
  get textContent() {
    return this.#texto + this.children.map(hijo =>
      typeof hijo === 'string' ? hijo : hijo.textContent).join('');
  }
  set textContent(texto) { this.#texto = String(texto); this.children = []; }
  append(...hijos) { this.children.push(...hijos); }
  replaceChildren(...hijos) { this.textContent = ''; this.append(...hijos); }
  addEventListener() {}
  set innerHTML(_) { assert.fail('El panel intentó interpretar HTML'); }
}

const elementos = new Map();
const document = {
  createElement: etiqueta => new Elemento(etiqueta),
  getElementById(id) {
    if (!elementos.has(id)) elementos.set(id, new Elemento());
    return elementos.get(id);
  },
  addEventListener() {},
};
const panel = vm.createContext({ document, setInterval() {}, fetch: () => new Promise(() => {}) });
const html = readFileSync(new URL('../../dashboard/templates/index.html', import.meta.url), 'utf8');
vm.runInContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], panel);

const id = 'a'.repeat(32);
const bloque = {
  header: { index: 0, timestamp: 1700000000, previous_hash: '0'.repeat(64), difficulty: 16 },
  hash: 'a'.repeat(64), transactions: [{}],
};
const simulacion = {
  doble_gasto: {
    success: false, description: 'Con 2 < 3 votos, el bloque se rechaza.',
    recommendations: ['Verificar consenso & quórum.'],
  },
  pow: { applicable: false, description: 'Consenso PBFT.' },
  _summary: { risk_label: 'BAJO', description: 'Laboratorio de enseñanza.' },
};
const respuestas = {
  '/blocks?page=0&size=10&order=desc': { blocks: [bloque] },
  [`/credentials/verify/${id}`]: { valid: true },
  '/security/attack-simulation': simulacion,
};
const peticionesPendientes = new Map();
panel.fetchJSON = async ruta => {
  if (peticionesPendientes.has(ruta)) {
    const respuesta = peticionesPendientes.get(ruta);
    peticionesPendientes.delete(ruta);
    return respuesta;
  }
  assert.ok(Object.hasOwn(respuestas, ruta), ruta);
  return { ok: true, data: respuestas[ruta] };
};

await panel.loadBlocks();
const tabla = document.getElementById('blocks-body');
const [fila] = tabla.children;
assert.equal(fila.className, 'block-row');
assert.deepEqual(fila.children.slice(0, 5).map(celda => celda.textContent), [
  '#0GÉNESIS', 'a'.repeat(20) + '…', '0'.repeat(20) + '…', '1', '16 bits',
]);
await panel.loadBlocks();
assert.equal(tabla.children.length, 1);

document.getElementById('verify-id').value = id;
await panel.verifyCredential();
const [imagen, leyenda] = document.getElementById('verify-qr').children;
const [enlace] = leyenda.children;
assert.equal(imagen.tagName, 'img');
assert.equal(imagen.src, `/credentials/${id}/qr`);
assert.equal(enlace.tagName, 'a');
assert.equal(enlace.href, `/verify/${id}`);
assert.match(document.getElementById('verify-result').textContent, /VÁLIDA Y ACTIVA/);

await panel.loadAttackSim();
const [informe] = document.getElementById('attack-results').children;
assert.equal(informe.tagName, 'pre');
assert.match(informe.textContent, /✓ \[PROTEGIDO\] DOBLE GASTO/);
assert.ok(informe.textContent.includes(simulacion.doble_gasto.description));
assert.ok(informe.textContent.includes(simulacion.doble_gasto.recommendations[0]));
assert.match(informe.textContent, /\[NO APLICA\] POW/);
assert.match(informe.textContent, /Σ RESUMEN \[BAJO\]/);

const idRevocada = 'b'.repeat(32);
const resultado = document.getElementById('verify-result');
const activa = { ok: true, data: respuestas[`/credentials/verify/${id}`] };
const revocada = {
  ok: true,
  data: { valid: false, status: 'REVOKED', verdict: 'REVOCADA', reason: 'Revocación sintética' },
};

function consultar(credencial) {
  let responder;
  const respuesta = new Promise(resolve => { responder = resolve; });
  peticionesPendientes.set(`/credentials/verify/${credencial}`, respuesta);
  document.getElementById('verify-id').value = credencial;
  return { finalizada: panel.verifyCredential(), responder };
}

function comprobarQr(credencial) {
  const [imagen, leyenda] = document.getElementById('verify-qr').children;
  assert.equal(imagen.src, `/credentials/${credencial}/qr`);
  assert.equal(leyenda.children[0].href, `/verify/${credencial}`);
}

function comprobarRevocada() {
  comprobarQr(idRevocada);
  assert.equal(resultado.textContent, '✗ CREDENCIAL REVOCADA\n\nRazón: Revocación sintética');
}

test('la consulta de otro ID retira el veredicto anterior durante la espera', async () => {
  document.getElementById('verify-id').value = id;
  await panel.verifyCredential();
  assert.match(resultado.textContent, /VÁLIDA Y ACTIVA/);

  const segunda = consultar(idRevocada);
  comprobarQr(idRevocada);
  assert.doesNotMatch(resultado.textContent, /VÁLIDA Y ACTIVA/);
  segunda.responder(revocada);
  await segunda.finalizada;
  comprobarRevocada();
});

test('la respuesta tardía de la credencial válida no reemplaza el veredicto de la revocada', async () => {
  const primera = consultar(id);
  const segunda = consultar(idRevocada);
  segunda.responder(revocada);
  await segunda.finalizada;
  comprobarRevocada();

  primera.responder(activa);
  await primera.finalizada;
  comprobarRevocada();
});

test('un error tardío del primer ID no reemplaza el veredicto de la revocada', async () => {
  const primera = consultar(id);
  const segunda = consultar(idRevocada);
  segunda.responder(revocada);
  await segunda.finalizada;
  comprobarRevocada();

  primera.responder({ ok: false, data: null });
  await primera.finalizada;
  comprobarRevocada();
});

test('una consulta vacía retira el QR y descarta la respuesta pendiente', async () => {
  const anterior = consultar(id);
  document.getElementById('verify-id').value = '  ';
  await panel.verifyCredential();
  anterior.responder(activa);
  await anterior.finalizada;
  assert.equal(document.getElementById('verify-qr').children.length, 0);
  assert.equal(resultado.textContent, '');
});

test('la emisión cambia el QR sin heredar el veredicto de una consulta pendiente', async (t) => {
  const emitida = 'c'.repeat(32);
  const anterior = consultar(id);
  const emision = {
    '/wallet/generate': { address: 'emisor de prueba' },
    '/credentials/issuers': {},
    '/credentials/issue': { credential_id: emitida, private_record: {} },
  };
  t.mock.method(panel, 'loadStats', () => {});
  t.mock.method(panel, 'fetchJSON', async ruta => {
    assert.ok(Object.hasOwn(emision, ruta), ruta);
    return { ok: true, data: emision[ruta] };
  });
  for (const campo of ['student-addr', 'student-name', 'degree', 'program']) {
    document.getElementById(campo).value = 'Prueba';
  }
  document.getElementById('grade').value = '80';
  await panel.generateWalletAndIssue();
  anterior.responder(activa);
  await anterior.finalizada;
  assert.equal(document.getElementById('verify-id').value, emitida);
  comprobarQr(emitida);
  assert.equal(resultado.textContent, '');
});
