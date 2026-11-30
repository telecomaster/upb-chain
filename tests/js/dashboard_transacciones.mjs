// Ejecuta el script del panel con un DOM mínimo que rechaza escrituras de HTML.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

class Elemento {
  children = [];
  style = { setProperty() {} };
  textContent = '';
  append(...hijos) { this.children.push(...hijos); }
  replaceChildren(...hijos) { this.children = hijos; this.textContent = ''; }
  addEventListener() {}
  set innerHTML(_) { assert.fail('El explorador intentó interpretar HTML'); }
  textos() { return [this.textContent, ...this.children.flatMap(h => h.textos())]; }
}
const feed = new Elemento();
const document = {
  createElement: () => new Elemento(),
  getElementById: id => id === 'tx-feed' ? feed : id.startsWith('block-detail-row-') ? null : new Elemento(),
  addEventListener() {},
};
const panel = vm.createContext({ document, setInterval() {}, fetch: () => new Promise(() => {}) });
const html = readFileSync(new URL('../../dashboard/templates/index.html', import.meta.url), 'utf8');
vm.runInContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], panel);
const tx = { type: 'DATA_RECORD', tx_id: 'abc', sender: 'UPB', transaction_type: 'alias antiguo' };
const bloque = { hash: 'bloque', header: { merkle_root: 'A < B & C', nonce: 0 }, transactions: [tx] };
panel.fetchJSON = async ruta => ({ ok: true, data: ruta === '/blocks/1' ? bloque : [tx] });
let detalle;
await panel.toggleBlockDetail({ insertAdjacentElement: (_, el) => { detalle = el; } }, 1);
await panel.loadPendingTransactions();
for (const vista of [detalle, feed]) {
  assert.ok(vista.textos().includes('DATA RECORD'));
  assert.ok(vista.textos().includes('abc'));
  assert.ok(!vista.textos().includes('alias antiguo'));
}
assert.ok(detalle.textos().includes(bloque.header.merkle_root));
