// Acciona la billetera real y controla las respuestas del nodo.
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
const credenciales = (...ids) => ({
  credentials: ids.map(id => ({
    credential_id: id, degree: 'Título sintético', issue_date: '2026-06-10',
    status: 'ACTIVE', openbadge_available: true,
  })),
});
const respuesta = valor => ({ ok: true, json: async () => valor });
const completarRespuestas = () => new Promise(resolve => setImmediate(resolve));

async function preparar(caso) {
  let pestanaActiva;
  function elemento(etiqueta) {
    const atributos = new Map();
    return {
      etiqueta, value: '', texto: '', style: {}, children: [],
      get textContent() { return this.texto; },
      set textContent(texto) {
        this.texto = String(texto);
        this.replaceChildren();
      },
      classList: { add() {}, remove() {}, toggle() {} },
      setAttribute(nombre, valor) { atributos.set(nombre, String(valor)); },
      getAttribute(nombre) { return atributos.get(nombre) ?? null; },
      focus() { pestanaActiva.foco = this; },
      contains(objetivo) {
        return this === objetivo || this.children.some(hijo => hijo.contains?.(objetivo));
      },
      querySelectorAll(selector) {
        assert.equal(selector, 'a[href]');
        return this.children.flatMap(hijo => hijo.querySelectorAll
          ? [...(hijo.etiqueta === 'a' && hijo.href ? [hijo] : []), ...hijo.querySelectorAll(selector)]
          : []);
      },
      replaceChildren(...children) {
        if (pestanaActiva.foco !== this && this.contains(pestanaActiva.foco)) {
          pestanaActiva.foco = pestanaActiva.cuerpo;
        }
        this.children = children;
      },
      append(...children) { this.children.push(...children); },
    };
  }
  function campo(id) {
    const { elementos } = pestanaActiva;
    if (!elementos.has(id)) elementos.set(id, elemento());
    return elementos.get(id);
  }
  const peticionesDiferidas = new Map();
  const datos = new Map();
  let cierreDescifrado;
  const subtle = webcrypto.subtle;
  Object.defineProperty(globalThis, 'crypto', {
    configurable: true,
    value: {
      getRandomValues: webcrypto.getRandomValues.bind(webcrypto),
      subtle: {
        importKey: subtle.importKey.bind(subtle),
        deriveKey: subtle.deriveKey.bind(subtle),
        encrypt: subtle.encrypt.bind(subtle),
        async decrypt(...args) {
          const cierre = cierreDescifrado;
          cierreDescifrado = undefined;
          if (cierre) {
            cierre.entrar();
            await cierre.espera;
          }
          return subtle.decrypt(...args);
        },
      },
    },
  });
  function diferirDescifrado() {
    let entrar, liberar;
    const iniciado = new Promise(resolve => { entrar = resolve; });
    const espera = new Promise(resolve => { liberar = resolve; });
    cierreDescifrado = { entrar, espera };
    return { iniciado, liberar };
  }
  globalThis.document = {
    getElementById: campo, createElement: elemento,
    get activeElement() { return pestanaActiva.foco; },
  };
  globalThis.location = { search: '' };
  globalThis.confirm = () => pestanaActiva.confirmar;
  globalThis.localStorage = {
    getItem(k) {
      if (pestanaActiva.fallaLectura) throw new Error('Lectura bloqueada');
      return datos.get(k) ?? null;
    },
    setItem(k, v) {
      if (pestanaActiva.fallaGuardado) throw new Error('Sin espacio');
      datos.set(k, v);
    },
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
    if (url.endsWith('/movements')) {
      const indice = direcciones.findIndex(direccion => url === `/accounts/${direccion}/movements`);
      assert.ok(indice >= 0);
      return respuesta({ movements: [{ direction: 'incoming', type: 'TOKEN_TRANSFER',
        height: 7, tx_id: 'tx-' + indice, amount: '9007199254740993' }] });
    }
    if (url.startsWith('/credentials/student/')) return respuesta(credenciales(ids[cuenta]));
    if (url.startsWith('/accounts/')) return respuesta({ balance: cuenta + 1, next_nonce: cuenta + 2 });
    if (url.startsWith('/badges/')) return respuesta({ badges: [{ name: 'Insignia ' + cuenta }] });
    return respuesta({ items: [], rules: [], elections: [] });
  };

  async function abrirPestana(nombre) {
    const cuerpo = elemento('body');
    const pestana = { cuerpo, foco: cuerpo, elementos: new Map(), confirmar: true,
      fallaGuardado: false, fallaLectura: false };
    const usar = () => { pestanaActiva = pestana; };
    usar();
    await import('../../dashboard/static/billetera.js?' + caso + '-' + nombre);
    return usar;
  }
  const usarInicial = await abrirPestana('inicial');
  const pulsar = id => campo(id).onclick();
  async function importar(cuenta, esperada = cuenta) {
    campo('clave').value = 'contraseña de prueba';
    campo('llave-import').value = llaves[cuenta];
    await pulsar('btn-importar');
    await completarRespuestas();
    assert.equal(campo('direccion').textContent, direcciones[esperada]);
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
    return { iniciada: pendiente.iniciada, responder: (...ids) => pendiente.responder(respuesta(credenciales(...ids))) };
  }
  function elementosDescarga() {
    return campo('credenciales').children.flatMap(fila => fila.children.filter(hijo => hijo.href));
  }
  function enlaces() {
    return elementosDescarga().map(enlace => enlace.href);
  }

  await importar(0);
  assert.deepEqual(enlaces(), descargar(ids[0]));
  async function reabrirCopia() {
    await abrirPestana('recarga');
    campo('clave').value = 'contraseña de prueba';
    await pulsar('btn-abrir');
    await completarRespuestas();
  }

  return { campo, importar, pulsar, detener, detenerCredenciales, elementosDescarga, enlaces,
    diferirDescifrado, leerCopia: () => datos.get('upb_wallet_v1'), reabrirCopia, abrirPestana, usarInicial,
    negarConfirmacion: () => { pestanaActiva.confirmar = false; },
    impedirGuardado: () => { pestanaActiva.fallaGuardado = true; },
    bloquearLectura: falla => { pestanaActiva.fallaLectura = falla; } };
}

test('los movimientos confirmados siguen a la cuenta activa durante cambios, errores y reintentos', async () => {
  const { campo, importar, pulsar, detener } = await preparar('movimientos');
  const lista = campo('movimientos');
  const aviso = campo('movimientos-estado');
  const consultar = cuenta => detener(`/accounts/${direcciones[cuenta]}/movements`);
  assert.match(lista.children[0].textContent, /Entrada · Transferencia · 9007199254740993 puntos · Bloque 7/);
  assert.equal(lista.children[0].children[0].textContent, 'tx-0');

  const vieja = consultar(0);
  const primera = pulsar('btn-refrescar');
  await vieja.iniciada;
  const nueva = consultar(1);
  await importar(1);
  await nueva.iniciada;
  assert.equal(lista.children.length, 0);
  vieja.responder(respuesta({ movements: [{ tx_id: 'anterior' }] }));
  await primera;
  assert.equal(lista.children.length, 0);
  nueva.responder(respuesta({ movements: [] }));
  await completarRespuestas();
  assert.match(aviso.textContent, /Sin movimientos confirmados/);

  const falla = consultar(1);
  const intento = pulsar('btn-refrescar');
  falla.responder({ ok: false, status: 503 });
  await intento;
  assert.match(aviso.textContent, /reintentar/);
  await pulsar('btn-refrescar');
  assert.equal(aviso.textContent, '');
  assert.equal(lista.children[0].children[0].textContent, 'tx-1');

  const tardia = consultar(1);
  const ultima = pulsar('btn-refrescar');
  await tardia.iniciada;
  await pulsar('btn-borrar');
  tardia.responder({ ok: false, status: 503 });
  await ultima;
  assert.equal(lista.children.length, 0);
  assert.equal(aviso.textContent, '');
});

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
  const { importar, pulsar, detenerCredenciales, enlaces, elementosDescarga } = await preparar('reemplazar');
  const anterior = detenerCredenciales(0);
  const actualizacion = pulsar('btn-refrescar');
  await anterior.iniciada;
  await importar(1);
  assert.deepEqual(enlaces(), descargar(ids[1]));
  const enlaceActual = elementosDescarga()[0];
  enlaceActual.focus();
  anterior.responder(ids[0]);
  await actualizacion;
  assert.deepEqual(enlaces(), descargar(ids[1]));
  assert.ok(document.activeElement === enlaceActual, 'Una respuesta obsoleta movió el foco');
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

test('la primera consulta fallida de otra cuenta no presenta estados anteriores', async () => {
  const { campo, detener, importar, enlaces, pulsar } = await preparar('primera-lectura');
  const primera = detener(ruta(1));
  await importar(1);
  await primera.iniciada;
  primera.responder({ ok: false, status: 503 });
  await completarRespuestas();

  const aviso = campo('credenciales-estado');
  assert.deepEqual(enlaces(), []);
  assert.match(aviso.textContent, /no se pudo.*credenciales/iu);
  assert.match(aviso.textContent, /Actualizar/u);
  assert.doesNotMatch(aviso.textContent, /última consulta exitosa|estados mostrados/iu);

  await pulsar('btn-refrescar');
  assert.equal(aviso.textContent, '');
  assert.deepEqual(enlaces(), descargar(ids[1]));
});

test('un 503 señala que la vigencia quedó desactualizada hasta la próxima consulta exitosa', async () => {
  const { campo, pulsar, detener, enlaces, elementosDescarga } = await preparar('vigencia');
  const aviso = campo('credenciales-estado');
  assert.match(campo('credenciales').children[0].textContent, /\(ACTIVE\)/u);
  assert.equal(aviso.textContent, '');

  const fallo = detener(ruta(0));
  const consulta = pulsar('btn-refrescar');
  await fallo.iniciada;
  const enlaceEnfocado = elementosDescarga()[0];
  enlaceEnfocado.focus();
  fallo.responder({ ok: false, status: 503 });
  await consulta;
  assert.match(aviso.textContent, /no se pudo actualizar.*vigencia/iu);
  assert.match(aviso.textContent, /última consulta exitosa/iu);
  assert.match(campo('credenciales').children[0].textContent, /\(ACTIVE\)/u);
  assert.deepEqual(enlaces(), descargar(ids[0]));
  assert.ok(document.activeElement === enlaceEnfocado, 'El error movió el foco de un enlace que sigue disponible');

  const recuperada = detener(ruta(0));
  const reintento = pulsar('btn-refrescar');
  await recuperada.iniciada;
  const revocada = credenciales(ids[0]);
  revocada.credentials[0].status = 'REVOKED';
  recuperada.responder(respuesta(revocada));
  await reintento;
  assert.equal(aviso.textContent, '');
  assert.match(campo('credenciales').children[0].textContent, /\(REVOKED\)/u);
  assert.deepEqual(enlaces(), descargar(ids[0]));
});

test('el cambio de cuenta quita el aviso y un error tardío de la anterior no lo restaura', async () => {
  const { campo, importar, pulsar, detener, detenerCredenciales, enlaces } = await preparar('vigencia-cuenta');
  const aviso = campo('credenciales-estado');
  const fallo = detener(ruta(0));
  const consulta = pulsar('btn-refrescar');
  await fallo.iniciada;
  fallo.responder({ ok: false, status: 503 });
  await consulta;
  assert.notEqual(aviso.textContent, '');

  const anterior = detener(ruta(0));
  const reintento = pulsar('btn-refrescar');
  await anterior.iniciada;
  const nueva = detenerCredenciales(1);
  await importar(1);
  await nueva.iniciada;
  assert.equal(aviso.textContent, '');
  assert.deepEqual(enlaces(), []);

  anterior.responder({ ok: false, status: 503 });
  await reintento;
  assert.equal(aviso.textContent, '');
  nueva.responder(ids[1]);
  await completarRespuestas();
  assert.deepEqual(enlaces(), descargar(ids[1]));
});

test('un 503 anterior no reaparece tras una actualización exitosa de la misma cuenta', async () => {
  const { campo, pulsar, detener, enlaces } = await preparar('vigencia-obsoleta');
  const anterior = detener(ruta(0));
  const consulta = pulsar('btn-refrescar');
  await anterior.iniciada;
  await pulsar('btn-refrescar');
  anterior.responder({ ok: false, status: 503 });
  await consulta;
  assert.equal(campo('credenciales-estado').textContent, '');
  assert.deepEqual(enlaces(), descargar(ids[0]));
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

test('cada descarga tiene un nombre accesible distinto con el título y el formato', async () => {
  const { pulsar, detenerCredenciales, elementosDescarga } = await preparar('nombres');
  const diplomas = ['a'.repeat(32), 'a'.repeat(31) + 'b'];
  const consulta = detenerCredenciales(0);
  const actualizacion = pulsar('btn-refrescar');
  await consulta.iniciada;
  consulta.responder(...diplomas);
  await actualizacion;

  const descargas = elementosDescarga();
  assert.deepEqual(descargas.map(enlace => enlace.href), diplomas.flatMap(descargar));
  const nombres = descargas.map(enlace => enlace.getAttribute('aria-label') ?? enlace.textContent);
  assert.equal(new Set(nombres).size, 4);
  for (const [indice, enlace] of descargas.entries()) {
    const [tipo, formato] = enlace.href.endsWith('/openbadge.svg') ? ['Open Badge', 'SVG'] : ['diploma', 'JSON'];
    const id = enlace.href.split('/')[2];
    const nombre = nombres[indice];
    assert.match(nombre, /^Descargar\b/u);
    assert.ok(nombre.includes(tipo));
    assert.ok(nombre.includes('firmado'));
    assert.ok(nombre.includes(formato));
    assert.ok(nombre.includes('Título sintético'));
    assert.ok(nombre.includes(id));
    assert.ok(nombre.includes(enlace.textContent));
  }
});

for (const [formato, indice] of [['SVG', 0], ['JSON', 1]]) {
  test(`Actualizar conserva el foco del ${formato} exacto al reordenar credenciales con el mismo título`, async () => {
    const { campo, pulsar, detener, detenerCredenciales, elementosDescarga } = await preparar(`foco-${formato}`);
    const inicial = detenerCredenciales(0);
    const primera = pulsar('btn-refrescar');
    await inicial.iniciada;
    inicial.responder(...ids);
    await primera;

    campo('btn-refrescar').focus();
    const pendiente = detener(ruta(0));
    const actualizacion = pulsar('btn-refrescar');
    await pendiente.iniciada;
    const anterior = elementosDescarga()[indice];
    anterior.focus();

    const reordenadas = credenciales(ids[1], ids[0]);
    for (const credencial of reordenadas.credentials) credencial.degree = 'Nuevo título sintético';
    reordenadas.credentials[1].status = 'REVOKED';
    pendiente.responder(respuesta(reordenadas));
    await actualizacion;

    const esperado = elementosDescarga()[indice + 2];
    assert.equal(esperado.href, anterior.href);
    assert.match(esperado.getAttribute('aria-label'), /Nuevo título sintético/u);
    assert.match(campo('credenciales').children[1].textContent, /\(REVOKED\)/u);
    assert.ok(document.activeElement === esperado,
      `Foco esperado en ${esperado.href}, actual: ${document.activeElement.href ?? document.activeElement.etiqueta}`);
  });

  test(`Actualizar devuelve el foco al control si desaparece el enlace ${formato}`, async () => {
    const { campo, pulsar, detener, elementosDescarga } = await preparar(`foco-sin-${formato}`);
    const pendiente = detener(ruta(0));
    const actualizacion = pulsar('btn-refrescar');
    await pendiente.iniciada;
    elementosDescarga()[indice].focus();

    const restantes = formato === 'SVG' ? credenciales(...ids) : credenciales(ids[1]);
    restantes.credentials[0].openbadge_available = false;
    pendiente.responder(respuesta(restantes));
    await actualizacion;

    assert.ok(document.activeElement === campo('btn-refrescar'),
      `Foco esperado en Actualizar, actual: ${document.activeElement.href ?? document.activeElement.etiqueta}`);
  });
}

test('Actualizar respeta el foco que el estudiante movió fuera de las descargas', async () => {
  const { campo, pulsar, detenerCredenciales, elementosDescarga } = await preparar('foco-externo');
  elementosDescarga()[0].focus();
  const pendiente = detenerCredenciales(0);
  const actualizacion = pulsar('btn-refrescar');
  await pendiente.iniciada;
  const externo = campo('llave-import');
  externo.focus();
  pendiente.responder(ids[0]);
  await actualizacion;
  assert.ok(document.activeElement === externo, 'Una lectura vigente tomó el foco de un campo externo');
});

test('reemplazar invalida una apertura anterior sin cambiar la copia guardada', async () => {
  const billetera = await preparar('apertura-reemplazada');
  const antes = billetera.leerCopia();
  const puerta = billetera.diferirDescifrado();
  const apertura = billetera.pulsar('btn-abrir');
  await puerta.iniciado;
  await billetera.importar(1);
  const guardada = billetera.leerCopia();
  const mensaje = billetera.campo('estado').textContent;
  assert.notEqual(guardada, antes);
  assert.equal(JSON.parse(guardada).v, 1);
  assert.deepEqual(billetera.enlaces(), descargar(ids[1]));
  puerta.liberar();
  await apertura;
  await completarRespuestas();
  const actual = {
    direccion: billetera.campo('direccion').textContent,
    mensaje: billetera.campo('estado').textContent,
    enlaces: billetera.enlaces(),
  };
  assert.equal(billetera.leerCopia(), guardada);
  await billetera.reabrirCopia();
  assert.equal(billetera.campo('direccion').textContent, direcciones[1]);
  assert.deepEqual(billetera.enlaces(), descargar(ids[1]));
  assert.deepEqual(actual, { direccion: direcciones[1], mensaje, enlaces: descargar(ids[1]) });
});

test('una contraseña de apertura anterior no pisa el mensaje de reemplazo', async () => {
  const billetera = await preparar('apertura-fallida-reemplazada');
  billetera.campo('clave').value = 'contraseña incorrecta';
  const puerta = billetera.diferirDescifrado();
  const apertura = billetera.pulsar('btn-abrir');
  await puerta.iniciado;
  await billetera.importar(1);
  const mensaje = billetera.campo('estado').textContent;
  puerta.liberar();
  await apertura;
  assert.equal(billetera.campo('estado').textContent, mensaje);
  assert.equal(billetera.campo('direccion').textContent, direcciones[1]);
  assert.deepEqual(billetera.enlaces(), descargar(ids[1]));
});

for (const [caso, impedir] of [['cancelación', 'negarConfirmacion'], ['fallo de guardado', 'impedirGuardado']]) {
  test('una apertura puede terminar tras ' + caso + ' del reemplazo', async () => {
    const billetera = await preparar('apertura-' + caso);
    const guardada = billetera.leerCopia();
    const puerta = billetera.diferirDescifrado();
    const apertura = billetera.pulsar('btn-abrir');
    await puerta.iniciado;
    billetera[impedir]();
    await billetera.importar(1, 0);
    puerta.liberar();
    await apertura;
    await completarRespuestas();
    assert.equal(billetera.leerCopia(), guardada);
    assert.equal(billetera.campo('direccion').textContent, direcciones[0]);
    assert.equal(billetera.campo('estado').textContent, 'Billetera abierta.');
    assert.deepEqual(billetera.enlaces(), descargar(ids[0]));
  });
}

for (const [caso, clave] of [['correcta', 'contraseña de prueba'], ['errónea', 'contraseña incorrecta']]) {
  test('un reemplazo desde otra pestaña invalida la apertura con contraseña ' + caso, async () => {
    const billetera = await preparar('entre-pestañas-' + caso);
    const copiaAnterior = billetera.leerCopia();
    const usarLectora = await billetera.abrirPestana('lectora');
    billetera.campo('clave').value = clave;
    const puerta = billetera.diferirDescifrado();
    const apertura = billetera.pulsar('btn-abrir');
    await puerta.iniciado;

    billetera.usarInicial();
    await billetera.importar(1);
    const guardada = billetera.leerCopia();
    assert.notEqual(guardada, copiaAnterior);
    assert.equal(JSON.parse(guardada).v, 1);
    assert.deepEqual(billetera.enlaces(), descargar(ids[1]));

    // El cambio ya está en el almacén compartido, pero el evento storage aún puede estar en cola.
    usarLectora();
    puerta.liberar();
    await apertura;
    await completarRespuestas();
    assert.equal(billetera.campo('direccion').textContent, '');
    assert.deepEqual(billetera.enlaces(), []);
    assert.doesNotMatch(billetera.campo('estado').textContent, /Contraseña incorrecta|Billetera abierta/u);
    assert.equal(billetera.leerCopia(), guardada);

    billetera.campo('clave').value = 'contraseña de prueba';
    await billetera.pulsar('btn-abrir');
    await completarRespuestas();
    assert.equal(billetera.campo('direccion').textContent, direcciones[1]);
    assert.deepEqual(billetera.enlaces(), descargar(ids[1]));
    assert.equal(billetera.leerCopia(), guardada);
  });
}

for (const [caso, impedir] of [['cancelación', 'negarConfirmacion'], ['fallo de guardado', 'impedirGuardado']]) {
  test('una apertura en otra pestaña conserva la copia tras ' + caso, async () => {
    const billetera = await preparar('entre-pestañas-' + caso);
    const guardada = billetera.leerCopia();
    const usarLectora = await billetera.abrirPestana('lectora');
    billetera.campo('clave').value = 'contraseña de prueba';
    const puerta = billetera.diferirDescifrado();
    const apertura = billetera.pulsar('btn-abrir');
    await puerta.iniciado;

    billetera.usarInicial();
    billetera[impedir]();
    await billetera.importar(1, 0);
    usarLectora();
    puerta.liberar();
    await apertura;
    await completarRespuestas();
    assert.equal(billetera.leerCopia(), guardada);
    assert.equal(billetera.campo('direccion').textContent, direcciones[0]);
    assert.equal(billetera.campo('estado').textContent, 'Billetera abierta.');
    assert.deepEqual(billetera.enlaces(), descargar(ids[0]));
  });
}

test('una apertura pendiente se puede reintentar si falla la comprobación del almacén', async () => {
  const billetera = await preparar('leer-copia-bloqueada');
  const guardada = billetera.leerCopia();
  await billetera.abrirPestana('lectora');
  billetera.campo('clave').value = 'contraseña de prueba';
  const puerta = billetera.diferirDescifrado();
  const apertura = billetera.pulsar('btn-abrir');
  await puerta.iniciado;
  billetera.bloquearLectura(true);
  puerta.liberar();
  await apertura;
  await completarRespuestas();
  assert.equal(billetera.campo('direccion').textContent, '');
  assert.deepEqual(billetera.enlaces(), []);
  assert.equal(billetera.leerCopia(), guardada);

  billetera.bloquearLectura(false);
  await billetera.pulsar('btn-abrir');
  await completarRespuestas();
  assert.equal(billetera.campo('direccion').textContent, direcciones[0]);
  assert.deepEqual(billetera.enlaces(), descargar(ids[0]));
  assert.equal(billetera.leerCopia(), guardada);
});
