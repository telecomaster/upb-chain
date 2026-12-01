import { arbolMerkle, compararClavesUnicode, fieldLeaf, parsearDivulgacion, valorCanonico } from './compromiso.js';

const hex32 = /^[0-9a-f]{32}$/;
const hex64 = /^[0-9a-f]{64}$/;
const esObjeto = (valor) => valor !== null && typeof valor === 'object' && !Array.isArray(valor);

class RegistroInvalido extends Error {}

export async function prepararDivulgacion(registro, compromiso) {
  if (!esObjeto(registro) || typeof registro.credential_id !== 'string' ||
      !hex32.test(registro.credential_id) || !esObjeto(registro.fields) || !esObjeto(registro.salts) ||
      typeof registro.fields_root !== 'string' || !hex64.test(registro.fields_root)) {
    throw new RegistroInvalido('El archivo no contiene un registro privado válido.');
  }
  if (compromiso?.credential_id !== registro.credential_id) {
    throw new RegistroInvalido('La credencial del registro no figura entre los diplomas confirmados de esta billetera.');
  }
  const campos = Object.keys(registro.fields).sort(compararClavesUnicode);
  if (!campos.length || campos.length !== Object.keys(registro.salts).length || campos.some((nombre) =>
    !Object.hasOwn(registro.salts, nombre) || typeof registro.salts[nombre] !== 'string' ||
    !hex32.test(registro.salts[nombre]))) {
    throw new RegistroInvalido('El registro debe contener una sal válida para cada campo.');
  }
  const hojas = await Promise.all(campos.map((nombre) =>
    fieldLeaf(nombre, registro.fields[nombre], registro.salts[nombre])));
  const arbol = await arbolMerkle(hojas);
  if (arbol.raiz !== registro.fields_root || arbol.raiz !== compromiso.fields_root) {
    throw new RegistroInvalido('El registro privado no coincide con el compromiso de la credencial.');
  }
  return {
    credential_id: registro.credential_id, fields_root: arbol.raiz, campos,
    fields: registro.fields, salts: registro.salts, arbol,
  };
}

export function crearPaqueteDivulgacion(preparada, seleccionados) {
  const elegidos = new Set(seleccionados);
  if (!elegidos.size || [...elegidos].some((nombre) => !Object.hasOwn(preparada.fields, nombre))) {
    throw new Error('Selecciona al menos un campo del registro.');
  }
  const revelados = preparada.campos.flatMap((nombre, indice) => elegidos.has(nombre) ? [{
    name: nombre, value: preparada.fields[nombre], salt: preparada.salts[nombre],
    proof: preparada.arbol.prueba(indice),
  }] : []);
  return { fields_root: preparada.fields_root, revealed: revelados };
}

export function iniciarDivulgacion($) {
  const archivo = $('divulgacion-archivo');
  if (archivo?.type !== 'file') return;
  const campos = $('divulgacion-campos');
  const opciones = $('divulgacion-opciones');
  const estado = $('divulgacion-estado');
  const descargar = $('divulgacion-descargar');
  let credenciales = new Map();
  let preparada = null;
  let casillas = [];
  let version = 0;

  function limpiarSeleccion() {
    version++;
    preparada = null;
    casillas = [];
    opciones.replaceChildren();
    campos.hidden = true;
    descargar.disabled = true;
    estado.textContent = '';
  }

  function compromisoConfirmado(registro) {
    return credenciales.get(registro.credential_id)?.fields_root === registro.fields_root;
  }

  archivo.onchange = async () => {
    limpiarSeleccion();
    const lectura = version;
    const seleccionado = archivo.files[0];
    if (!seleccionado) return;
    estado.textContent = 'Comprobando el registro privado…';
    let registro;
    try {
      registro = parsearDivulgacion(await seleccionado.text());
    } catch {
      if (lectura === version) {
        archivo.value = '';
        estado.textContent = 'No se pudo leer el registro privado como JSON.';
      }
      return;
    }
    if (lectura !== version) return;
    try {
      const verificada = await prepararDivulgacion(registro, credenciales.get(registro?.credential_id));
      if (lectura !== version) return;
      if (!compromisoConfirmado(verificada)) {
        throw new RegistroInvalido('La credencial ya no figura con este compromiso en la billetera.');
      }
      const etiquetas = [];
      casillas = verificada.campos.map((nombre) => {
        const casilla = document.createElement('input');
        casilla.type = 'checkbox';
        casilla.value = nombre;
        const etiqueta = document.createElement('label');
        etiqueta.append(casilla, ' ', nombre, ': ', valorCanonico(verificada.fields[nombre]));
        etiquetas.push(etiqueta);
        return casilla;
      });
      preparada = verificada;
      opciones.replaceChildren(...etiquetas);
      campos.hidden = false;
      estado.textContent = 'Registro comprobado. Selecciona los campos que quieres compartir.';
    } catch (error) {
      if (lectura === version) {
        archivo.value = '';
        estado.textContent = error instanceof RegistroInvalido ? error.message
          : 'No se pudo comprobar el registro privado.';
      }
    }
  };

  opciones.onchange = () => {
    descargar.disabled = !casillas.some((casilla) => casilla.checked);
  };

  descargar.onclick = () => {
    if (!preparada || descargar.disabled) return;
    const paquete = crearPaqueteDivulgacion(preparada, casillas.filter((casilla) => casilla.checked)
      .map((casilla) => casilla.value));
    const blob = new Blob([valorCanonico(paquete) + '\n'], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const enlace = document.createElement('a');
    enlace.href = url;
    enlace.download = 'divulgacion-' + preparada.credential_id + '.json';
    enlace.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return {
    limpiar() {
      limpiarSeleccion();
      credenciales.clear();
      archivo.value = '';
    },
    actualizarCredenciales(confirmadas) {
      credenciales = new Map(confirmadas.map((credencial) => [credencial.credential_id, credencial]));
      if (preparada && !compromisoConfirmado(preparada)) {
        const focoEnCampos = campos.contains(document.activeElement);
        limpiarSeleccion();
        archivo.value = '';
        if (focoEnCampos) archivo.focus();
        estado.textContent = 'La credencial ya no figura con este compromiso en la billetera.';
      }
    },
  };
}
