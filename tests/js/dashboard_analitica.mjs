// Ejecuta el script real del panel con respuestas HTTP en un orden controlado.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { setImmediate as siguienteTurno } from 'node:timers/promises';
import vm from 'node:vm';

const html = readFileSync(new URL('../../dashboard/templates/index.html', import.meta.url), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

function diferida() {
  let resolver;
  const promesa = new Promise(resolve => { resolver = resolve; });
  return { promesa, resolver };
}

function http(status, datos) {
  return { status, ok: status === 200, json: async () => datos };
}

function informe(altura, votos) {
  return {
    generated_at: 1700000000.125, chain_height: altura, throughput_tps: votos, avg_block_time_s: 6,
    credential_stats: { active: 0 }, tx_type_distribution: { VOTE: { count: votos } },
  };
}

const detector = http(200, { label: 'sintético', min_samples: 20 });
const ocupado = http(503, { detail: 'Ya hay un análisis en curso' });

function panelConTransporte(fetch, { inicio = false } = {}) {
  const elementos = new Map();
  const periodicos = new Map();
  const graficos = [];
  const exportaciones = [];
  const descargas = [];
  const elemento = () => ({
    textContent: '', getContext: () => ({}), addEventListener() {}, remove() {},
    click() { descargas.push(this.download); },
  });
  const document = {
    addEventListener() {}, body: { appendChild() {} }, createElement: elemento,
    getElementById(id) {
      if (!elementos.has(id)) elementos.set(id, elemento());
      return elementos.get(id);
    },
  };
  const panel = vm.createContext({
    document, Blob,
    Chart: class {
      constructor(_contexto, grafico) { graficos.push(grafico.data.datasets[0].data[0]); }
      destroy() {}
    },
    URL: {
      createObjectURL(blob) { exportaciones.push(blob); return 'blob:prueba'; },
      revokeObjectURL() {},
    },
    setInterval(accion, intervalo) { periodicos.set(intervalo, accion); },
    setTimeout(accion) { accion(); },
    fetch: async url => /\/ai\/(analytics|anomaly\/stats)$/.test(url) ? fetch(url) : http(404, {}),
  });

  const fuente = inicio ? script : script.replace(/^loadAnalytics\(\);$/m, '');
  vm.runInContext(fuente, panel);
  return { panel, document, elemento, graficos, exportaciones, descargas,
    sondear: periodicos.get(30000) };
}

test('el arranque, el sondeo, el botón de análisis y la exportación comparten un informe en curso', async () => {
  const calculo = diferida();
  let consultas = 0;
  const d = panelConTransporte(async url => {
    if (url.endsWith('/ai/analytics')) return ++consultas === 1 ? calculo.promesa : ocupado;
    return detector;
  }, { inicio: true });

  await siguienteTurno();
  assert.equal(consultas, 1);
  const sondeo = d.sondear();
  const analisisManual = d.panel.loadAnalytics();
  const exportacion = d.panel.exportReport(d.elemento());
  await siguienteTurno();
  const esperado = informe(2, 9);
  calculo.resolver(http(200, esperado));
  await Promise.all([sondeo, analisisManual, exportacion]);

  assert.deepEqual({ consultas, descargas: d.descargas.length, graficos: d.graficos },
    { consultas: 1, descargas: 1, graficos: [9] });
  assert.deepEqual(JSON.parse(await d.exportaciones[0].text()), esperado);
});

test('una lectura tardía del detector no deja el gráfico anterior junto al TPS nuevo', async () => {
  const detectorAnterior = diferida();
  let informes = 0;
  let lecturas = 0;
  const d = panelConTransporte(async url => {
    if (url.endsWith('/ai/analytics')) return http(200, informe(++informes, informes * 10));
    return ++lecturas === 1 ? detectorAnterior.promesa : http(200, { label: 'nuevo', min_samples: 30 });
  });

  const anterior = d.sondear();
  await siguienteTurno();
  assert.equal(informes, 1);
  const nuevo = d.panel.loadAnalytics();
  await siguienteTurno();
  detectorAnterior.resolver(http(200, { label: 'anterior', min_samples: 20 }));
  await Promise.all([anterior, nuevo]);

  assert.deepEqual({
    informes,
    votos: d.graficos.at(-1),
    tps: Number(d.document.getElementById('ai-tps').textContent),
  }, { informes: 2, votos: 20, tps: 20 });
  assert.match(d.document.getElementById('ai-model-status').textContent, /nuevo.*30/);
});

test('tras un informe ocupado, se puede volver a exportar desde el mismo botón', async () => {
  let consultas = 0;
  const d = panelConTransporte(async url => {
    assert.ok(url.endsWith('/ai/analytics'), url);
    return ++consultas === 1 ? ocupado : http(200, informe(1, 4));
  });
  const boton = d.elemento();
  boton.textContent = 'Exportar Reporte';

  await d.panel.exportReport(boton);
  assert.equal(d.descargas.length, 0);
  assert.equal(boton.disabled, false);
  await d.panel.exportReport(boton);
  assert.equal(consultas, 2);
  assert.equal(d.descargas.length, 1);
  assert.match(d.descargas[0], /^upbchain-report-\d{4}-\d{2}-\d{2}\.json$/);
});
