// Ejecuta las acciones del panel con respuestas de API y un DOM que rechaza escrituras de HTML.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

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
panel.fetchJSON = async ruta => {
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
