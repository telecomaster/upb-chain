// Acciona el formulario y el selector de archivos con respuestas de una cadena de prueba.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { setImmediate as siguienteTurno } from 'node:timers/promises';

const { diplomas: [a, b], respuestas, ausente } = JSON.parse(readFileSync(0, 'utf-8'));
const ruta = id => '/credentials/verify/' + id;
const rutaPrueba = id => '/tx/' + respuestas[ruta(id)].tx_id + '/proof';
const rutaAnclas = id => '/anchors?from_block=' + respuestas[ruta(id)].block_index;
const lineas = paquete => paquete.revealed.map(campo =>
  '✔ ' + campo.name + ': ' + JSON.stringify(campo.value));

function pendiente() {
  let resolver;
  const promesa = new Promise(resolve => { resolver = resolve; });
  return { promesa, resolver };
}

function simularCamara(video) {
  const solicitudes = [];
  let permiso, deteccion;
  video.hidden = true;
  video.srcObject = null;
  video.play = async () => {};
  globalThis.window = globalThis;
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: { mediaDevices: {
      async getUserMedia() {
        const pista = { readyState: 'live', stop() { this.readyState = 'ended'; } };
        const flujo = { getTracks: () => [pista] };
        const solicitud = { pista, flujo };
        solicitudes.push(solicitud);
        const espera = permiso;
        permiso = undefined;
        if (espera) {
          espera.inicio.resolver(solicitud);
          await espera.fin.promesa;
        }
        return flujo;
      },
    } },
  });
  globalThis.BarcodeDetector = class {
    async detect(video) {
      const espera = deteccion;
      deteccion = undefined;
      if (!espera) return new Promise(() => {});
      espera.inicio.resolver(video.srcObject);
      return espera.fin.promesa;
    }
  };
  return {
    solicitudes,
    diferirPermiso() {
      const inicio = pendiente(), fin = pendiente();
      permiso = { inicio, fin };
      return { inicio: inicio.promesa, liberar: fin.resolver };
    },
    diferirDeteccion() {
      const inicio = pendiente(), fin = pendiente();
      deteccion = { inicio, fin };
      return { inicio: inicio.promesa, leer: id => fin.resolver([{ rawValue: '/verify/' + id }]) };
    },
  };
}

function elemento() {
  const eventos = new Map();
  let texto = '', valor = '';
  const nodo = {
    children: [], files: [], className: '',
    classList: {
      add(clase) {
        const clases = nodo.className.split(' ').filter(Boolean);
        nodo.className = [...new Set([...clases, clase])].join(' ');
      },
    },
    get value() { return valor; },
    set value(nuevo) { valor = nuevo; if (nuevo === '') this.files = []; },
    get textContent() { return texto + this.children.map(nodo => nodo.textContent).join(''); },
    set textContent(nuevo) { texto = String(nuevo); this.children = []; },
    addEventListener: (tipo, ejecutar) => eventos.set(tipo, ejecutar),
    emitir(tipo) { eventos.get(tipo)({ target: this, preventDefault() {} }); },
    append(...hijos) { this.children.push(...hijos); },
    replaceChildren(...hijos) { this.textContent = ''; this.append(...hijos); },
  };
  return nodo;
}

async function preparar(caso, conSubtle = true) {
  const elementos = new Map();
  function campo(id) {
    if (!elementos.has(id)) elementos.set(id, elemento());
    return elementos.get(id);
  }
  const peticiones = new Map();
  const solicitudes = [];
  const respuesta = (valor, status = 200) => ({ ok: status === 200, status, json: async () => valor });
  globalThis.fetch = async (url, { signal }) => {
    solicitudes.push(url);
    const bloqueo = peticiones.get(url);
    if (!bloqueo) {
      assert.ok(Object.hasOwn(respuestas, url), url);
      return respuesta(respuestas[url]);
    }
    peticiones.delete(url);
    bloqueo.inicio.resolver(signal);
    return bloqueo.fin.promesa;
  };
  globalThis.document = { getElementById: campo, createElement: elemento, body: { dataset: {} } };
  let urlVisible;
  globalThis.history = { replaceState(_estado, _titulo, url) { urlVisible = url; } };

  // Se conserva SHA-256 real, con resolución inmediata salvo cuando el caso difiere una prueba.
  let siguienteHash;
  const digest = async (algoritmo, bytes) => {
    const bloqueo = siguienteHash;
    siguienteHash = undefined;
    if (bloqueo) {
      bloqueo.inicio.resolver();
      await bloqueo.fin.promesa;
    }
    assert.equal(algoritmo, 'SHA-256');
    return Uint8Array.from(createHash('sha256').update(bytes).digest()).buffer;
  };
  Object.defineProperty(globalThis, 'crypto', {
    configurable: true, value: conSubtle ? { subtle: { digest } } : {},
  });

  await import('../../dashboard/static/kiosco.js?' + caso);
  function seleccionar(id) {
    campo('id').value = id;
    campo('form-id').emitir('submit');
  }
  const archivo = campo('archivo');
  const salida = campo('divulgacion-res');
  function subir(paquete, leer = async () => JSON.stringify(paquete)) {
    archivo.value = 'diploma.json';
    archivo.files = [{ text: leer }];
    archivo.emitir('change');
  }
  function diferir(url) {
    const inicio = pendiente(), fin = pendiente();
    peticiones.set(url, { inicio, fin });
    return {
      inicio: inicio.promesa,
      liberar: (valor = respuestas[url], status = 200) => fin.resolver(respuesta(valor, status)),
    };
  }
  function diferirHash() {
    const inicio = pendiente(), fin = pendiente();
    siguienteHash = { inicio, fin };
    return { inicio: inicio.promesa, liberar: fin.resolver };
  }
  const revelados = () => salida.children.map(nodo => nodo.textContent);

  async function esperar(condicion, mensaje) {
    const limite = Date.now() + 2000;
    while (!condicion()) {
      assert.ok(Date.now() < limite, mensaje);
      await siguienteTurno();
    }
  }
  async function ver(id) {
    const anclas = diferir(rutaAnclas(id));
    seleccionar(id);
    await anclas.inicio;
    anclas.liberar();
    await siguienteTurno();
    comprobar(id);
  }
  function comprobar(id) {
    assert.equal(urlVisible, '/kiosco/' + id);
    assert.equal(campo('veredicto').textContent, respuestas[ruta(id)].verdict);
    assert.ok(campo('detalle').textContent.includes(id));
    assert.match(campo('prueba').textContent, /^Verificado en este dispositivo/);
  }
  async function revelar(paquete) {
    subir(paquete);
    await esperar(() => revelados().length === paquete.revealed.length, 'Campos divulgados');
    assert.deepEqual(revelados(), lineas(paquete));
  }
  return { campo, seleccionar, ver, comprobar, diferir, diferirHash, archivo, salida, subir, revelar, revelados,
    esperar, solicitudes, get url() { return urlVisible; } };
}

function comprobarIdInvalido(kiosco, entrada) {
  assert.equal(kiosco.campo('id').value, entrada);
  assert.match(kiosco.campo('aviso-cam').textContent, /ID no válido/u);
  assert.equal(kiosco.campo('resultado').hidden, true);
  assert.equal(kiosco.url, '/kiosco');
  assert.equal(kiosco.archivo.value, '');
  assert.equal(kiosco.archivo.files.length, 0);
  for (const campo of ['veredicto', 'motivo', 'detalle', 'prueba', 'pbft', 'divulgacion-res']) {
    assert.equal(kiosco.campo(campo).textContent, '', campo);
  }
}

for (const [caso, entrada] of [['vacío', ''], ['malformado', 'diploma-incompleto']]) {
  test('un ID manual ' + caso + ' quita el resultado y la divulgación del diploma anterior', async () => {
    const kiosco = await preparar('manual-' + caso);
    await kiosco.ver(a.id);
    await kiosco.revelar(a.paquete);
    const peticiones = [...kiosco.solicitudes];

    kiosco.seleccionar(entrada);
    comprobarIdInvalido(kiosco, entrada);
    assert.deepEqual(kiosco.solicitudes, peticiones);

    await kiosco.ver(b.id);
    assert.equal(kiosco.campo('aviso-cam').textContent, '');
    await kiosco.revelar(b.paquete);
  });
}

test('un ID manual inválido cancela la consulta y la lectura QR pendientes', async () => {
  const kiosco = await preparar('manual-invalido-con-pendientes');
  const video = kiosco.campo('video');
  const camara = simularCamara(video);
  const consulta = kiosco.diferir(ruta(a.id));
  kiosco.seleccionar(a.id);
  const senal = await consulta.inicio;
  const lectura = camara.diferirDeteccion();
  kiosco.campo('btn-escanear').emitir('click');
  await lectura.inicio;

  kiosco.seleccionar('incompleto');
  const pista = camara.solicitudes[0].pista;
  const camaraCerrada = video.hidden && pista.readyState === 'ended';
  consulta.liberar();
  lectura.leer(b.id);
  await siguienteTurno();

  assert.equal(senal.aborted, true);
  assert.equal(camaraCerrada, true);
  assert.deepEqual(kiosco.solicitudes, [ruta(a.id)]);
  comprobarIdInvalido(kiosco, 'incompleto');
});

test('un envío manual inválido impide que reaparezca una divulgación en comprobación', async () => {
  const kiosco = await preparar('manual-invalido-con-divulgacion');
  await kiosco.ver(a.id);
  const hash = kiosco.diferirHash();
  kiosco.subir(a.paquete);
  await hash.inicio;

  kiosco.seleccionar('');
  hash.liberar();
  await siguienteTurno();

  assert.equal(kiosco.salida.textContent, '');
  comprobarIdInvalido(kiosco, '');
});

test('al verificar otro diploma se retiran el archivo y los campos visibles de inmediato', async () => {
  const kiosco = await preparar('cambio');
  await kiosco.ver(a.id);
  await kiosco.revelar(a.paquete);
  const otra = kiosco.diferir(ruta(b.id));
  kiosco.seleccionar(b.id);
  await otra.inicio;
  assert.equal(kiosco.archivo.value, '');
  assert.equal(kiosco.archivo.files.length, 0);
  assert.equal(kiosco.salida.textContent, '');
  const anclas = kiosco.diferir(rutaAnclas(b.id));
  otra.liberar();
  await anclas.inicio;
  anclas.liberar();
  await kiosco.revelar(b.paquete);
});

test('un estado tardío no reemplaza el diploma seleccionado ni su compromiso', async () => {
  const kiosco = await preparar('estado');
  const anterior = kiosco.diferir(ruta(a.id));
  kiosco.seleccionar(a.id);
  await anterior.inicio;
  await kiosco.ver(b.id);
  anterior.liberar();
  await siguienteTurno();
  kiosco.comprobar(b.id);
  assert.ok(!kiosco.campo('detalle').textContent.includes(a.id));
  await kiosco.revelar(b.paquete);
});

test('un error tardío al leer la prueba de otro diploma no cambia el resultado', async () => {
  const kiosco = await preparar('prueba');
  const anterior = kiosco.diferir(rutaPrueba(a.id));
  kiosco.seleccionar(a.id);
  await anterior.inicio;
  await kiosco.ver(b.id);
  anterior.liberar(null, 503);
  await siguienteTurno();
  kiosco.comprobar(b.id);
});

for (const status of [200, 503]) {
  test('un anclaje tardío con HTTP ' + status + ' no altera el diploma vigente', async () => {
    const kiosco = await preparar('ancla-' + status);
    const anterior = kiosco.diferir(rutaAnclas(a.id));
    kiosco.seleccionar(a.id);
    await anterior.inicio;
    await kiosco.ver(b.id);
    const motivo = kiosco.campo('motivo').textContent;
    anterior.liberar({ anchors: [{ status: 'pending', block_index: 1 }] }, status);
    await siguienteTurno();
    assert.equal(kiosco.campo('motivo').textContent, motivo);
    kiosco.comprobar(b.id);
  });
}

test('la lectura de un archivo anterior no altera la divulgación del diploma vigente', async () => {
  const kiosco = await preparar('lectura');
  await kiosco.ver(a.id);
  const anterior = pendiente();
  kiosco.subir(a.paquete, () => anterior.promesa);
  await kiosco.ver(b.id);
  await kiosco.revelar(b.paquete);
  anterior.resolver(JSON.stringify(a.paquete));
  await siguienteTurno();
  assert.deepEqual(kiosco.revelados(), lineas(b.paquete));
});

test('la comprobación criptográfica anterior no vuelve a mostrar campos tras cambiar de diploma', async () => {
  const kiosco = await preparar('hash');
  await kiosco.ver(a.id);
  const anterior = kiosco.diferirHash();
  kiosco.subir(a.paquete);
  await anterior.inicio;
  await kiosco.ver(b.id);
  anterior.liberar();
  await siguienteTurno();
  assert.equal(kiosco.salida.textContent, '');
});

test('cargar otro archivo para el mismo diploma sustituye la selección pendiente', async () => {
  const kiosco = await preparar('archivo');
  await kiosco.ver(a.id);
  const anterior = pendiente();
  kiosco.subir(a.paquete, () => anterior.promesa);
  await kiosco.revelar(a.otro);
  anterior.resolver(JSON.stringify(a.paquete));
  await siguienteTurno();
  assert.deepEqual(kiosco.revelados(), lineas(a.otro));
});

test('en HTTP local se comprueban la inclusión y una divulgación sin crypto.subtle', async () => {
  const kiosco = await preparar('http', false);
  kiosco.seleccionar(a.id);
  await kiosco.esperar(() => kiosco.campo('prueba').textContent !== '', 'Resultado de la prueba en HTTP');
  kiosco.comprobar(a.id);
  assert.equal(kiosco.salida.textContent, '');
  await kiosco.revelar(a.paquete);
});

test('solo una emisión pendiente indica que la credencial aún no está en un bloque', async () => {
  const kiosco = await preparar('pendiente-ausente');
  const consultaPendiente = kiosco.diferir(ruta(a.id));
  kiosco.seleccionar(a.id);
  await consultaPendiente.inicio;
  consultaPendiente.liberar(a.pendiente);
  await siguienteTurno();
  assert.equal(kiosco.campo('veredicto').textContent, 'PENDIENTE');
  assert.match(kiosco.campo('motivo').textContent, /pendiente de minado/u);
  assert.match(kiosco.campo('prueba').textContent, /credencial aún no está en un bloque/u);

  kiosco.seleccionar(ausente);
  await siguienteTurno();
  assert.equal(kiosco.campo('veredicto').textContent, 'NO ENCONTRADA');
  assert.equal(kiosco.campo('motivo').textContent, 'Credencial no encontrada');
  assert.deepEqual(kiosco.campo('detalle').children.map(nodo => nodo.textContent), ['ID', ausente]);
  assert.equal(kiosco.campo('prueba').textContent, '');
  assert.deepEqual(kiosco.solicitudes, [ruta(a.id), ruta(ausente)]);
});

test('un fallo de anclaje conserva la prueba local y permite volver a consultar', async () => {
  const kiosco = await preparar('503-ancla');
  const ancla = kiosco.diferir(rutaAnclas(a.id));
  kiosco.seleccionar(a.id);
  await ancla.inicio;
  kiosco.comprobar(a.id);
  const prueba = kiosco.campo('prueba');
  const resumen = prueba.textContent;
  const comprobaciones = kiosco.campo('pbft').textContent;
  const motivo = kiosco.campo('motivo');
  const motivoInicial = motivo.textContent;
  assert.equal(prueba.className, 'prueba ok');
  assert.match(comprobaciones, /✔/u);

  ancla.liberar(null, 503);
  await siguienteTurno();
  kiosco.comprobar(a.id);
  assert.equal(prueba.textContent, resumen);
  assert.equal(prueba.className, 'prueba ok');
  assert.equal(kiosco.campo('pbft').textContent, comprobaciones);
  assert.ok(motivo.textContent.startsWith(motivoInicial));
  assert.match(motivo.textContent, /No se pudo consultar el anclaje en Bitcoin/u);

  const reintento = kiosco.diferir(rutaAnclas(a.id));
  const bitcoin = kiosco.diferir('/anchors/1/bitcoin');
  kiosco.seleccionar(a.id);
  await reintento.inicio;
  reintento.liberar({ anchors: [{ status: 'upgraded', block_index: 1, block_hash: 'aa' }] });
  await bitcoin.inicio;
  bitcoin.liberar({ status: 'unverifiable', block_hash: 'aa' });
  await siguienteTurno();
  kiosco.comprobar(a.id);
  assert.match(motivo.textContent, /Prueba no verificable con la referencia Bitcoin del nodo \(bloque 1\)/u);
  assert.doesNotMatch(motivo.textContent, /Anclaje verificado/u);
  assert.doesNotMatch(motivo.textContent, /No se pudo consultar el anclaje en Bitcoin/u);
});

test('el kiosco atribuye la verificación Bitcoin a la referencia del nodo', async () => {
  const kiosco = await preparar('ancla-verificada');
  const ancla = kiosco.diferir(rutaAnclas(a.id));
  const bitcoin = kiosco.diferir('/anchors/1/bitcoin');
  kiosco.seleccionar(a.id);
  await ancla.inicio;
  ancla.liberar({ anchors: [{ status: 'upgraded', block_index: 1, block_hash: 'aa' }] });
  await bitcoin.inicio;
  bitcoin.liberar({ status: 'verified', block_hash: 'aa', height: 358391 });
  await siguienteTurno();
  assert.match(kiosco.campo('motivo').textContent,
    /Anclaje verificado por el nodo con su referencia Bitcoin \(altura Bitcoin 358391\) \(bloque 1\)/u);
});

test('un fallo de la consulta de prueba informa el error y admite otro intento', async () => {
  const kiosco = await preparar('503-prueba-actual');
  const lectura = kiosco.diferir(rutaPrueba(a.id));
  kiosco.seleccionar(a.id);
  await lectura.inicio;
  lectura.liberar(null, 503);
  await siguienteTurno();
  const prueba = kiosco.campo('prueba');
  assert.match(prueba.textContent, /No se pudo comprobar la prueba: .*503/u);
  assert.equal(prueba.className, 'prueba mal');
  assert.equal(kiosco.campo('pbft').textContent, '');
  assert.ok(!kiosco.solicitudes.includes(rutaAnclas(a.id)));
  await kiosco.ver(a.id);
});

test('verificar por ID detiene la cámara y descarta un código que todavía se estaba leyendo', async () => {
  const kiosco = await preparar('manual-durante-deteccion');
  const video = kiosco.campo('video');
  const camara = simularCamara(video);
  const lecturaAnterior = camara.diferirDeteccion();
  kiosco.campo('btn-escanear').emitir('click');
  await lecturaAnterior.inicio;
  const [anterior] = camara.solicitudes;
  assert.equal(video.hidden, false);
  assert.equal(anterior.pista.readyState, 'live');

  await kiosco.ver(a.id);
  const cerradaAlVerificar = video.hidden && anterior.pista.readyState === 'ended';
  lecturaAnterior.leer(b.id);
  await siguienteTurno();
  assert.deepEqual({
    cerradaAlVerificar,
    consultoQrTardio: kiosco.solicitudes.includes(ruta(b.id)),
  }, { cerradaAlVerificar: true, consultoQrTardio: false });
  assert.equal(kiosco.campo('id').value, a.id);
  kiosco.comprobar(a.id);

  const nueva = camara.diferirDeteccion();
  kiosco.campo('btn-escanear').emitir('click');
  const flujoNuevo = await nueva.inicio;
  assert.notEqual(flujoNuevo, anterior.flujo);
  nueva.leer(b.id);
  await kiosco.esperar(() => kiosco.solicitudes.includes(rutaAnclas(b.id)), 'Prueba del nuevo escaneo');
  kiosco.comprobar(b.id);
  assert.equal(kiosco.campo('id').value, b.id);
  assert.equal(camara.solicitudes[1].pista.readyState, 'ended');
  assert.equal(video.hidden, true);
});

test('un permiso anterior no desplaza la cámara que se abrió en el nuevo escaneo', async () => {
  const kiosco = await preparar('permiso-demorado');
  const video = kiosco.campo('video');
  const camara = simularCamara(video);
  const permiso = camara.diferirPermiso();
  kiosco.campo('btn-escanear').emitir('click');
  const anterior = await permiso.inicio;
  await kiosco.ver(a.id);
  assert.equal(video.hidden, true);

  const nueva = camara.diferirDeteccion();
  kiosco.campo('btn-escanear').emitir('click');
  const flujoNuevo = await nueva.inicio;
  permiso.liberar();
  await siguienteTurno();
  assert.equal(anterior.pista.readyState, 'ended');
  assert.equal(video.srcObject, flujoNuevo);
  assert.equal(video.hidden, false);
  assert.equal(camara.solicitudes[1].pista.readyState, 'live');
  assert.equal(kiosco.campo('id').value, a.id);
  kiosco.comprobar(a.id);

  nueva.leer(b.id);
  await kiosco.esperar(() => kiosco.solicitudes.includes(rutaAnclas(b.id)), 'Prueba del nuevo escaneo');
  kiosco.comprobar(b.id);
  assert.equal(kiosco.campo('id').value, b.id);
});
