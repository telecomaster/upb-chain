// SHA-256, árbol Merkle y compromiso de campos empleados por el kiosco y la billetera.
import { sha256 as sha256Bytes } from './vendor/noble-secp256k1.bundle.js';

const enc = new TextEncoder();

function aHex(buf) {
  return Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, '0')).join('');
}
function deHex(h) {
  if (h.length % 2 || /[^0-9a-f]/i.test(h)) throw new Error('hex inválido');
  const out = new Uint8Array(h.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(h.slice(2 * i, 2 * i + 2), 16);
  return out;
}
export async function sha256Hex(bytes) {
  // En la LAN por HTTP el navegador puede no ofrecer Web Crypto.
  const subtle = globalThis.crypto?.subtle;
  if (subtle) return aHex(await subtle.digest('SHA-256', bytes));
  return aHex(sha256Bytes(bytes));
}
export const sha256Texto = (t) => sha256Hex(enc.encode(t));

export async function arbolMerkle(hojas) {
  let nivel = [...hojas];
  const niveles = [];
  while (nivel.length > 1) {
    if (nivel.length % 2) nivel.push(nivel[nivel.length - 1]);
    niveles.push(nivel);
    const siguiente = [];
    for (let i = 0; i < nivel.length; i += 2) {
      siguiente.push(await sha256Texto(nivel[i] + nivel[i + 1]));
    }
    nivel = siguiente;
  }
  return {
    raiz: nivel[0] ?? await sha256Hex(new Uint8Array(0)),
    prueba(indice) {
      return niveles.map((nivel) => {
        const hermano = { hash: nivel[indice ^ 1], position: indice % 2 ? 'left' : 'right' };
        indice = Math.floor(indice / 2);
        return hermano;
      });
    },
  };
}

export async function merkleRootFromLeaves(hojas) {
  return (await arbolMerkle(hojas)).raiz;
}

// Recalcula la raíz desde la hoja y el camino [{hash, position: 'left'|'right'}].
export async function verifyProof(hoja, prueba, raiz) {
  let actual = hoja;
  for (const paso of prueba) {
    if (paso.position === 'left') actual = await sha256Texto(paso.hash + actual);
    else if (paso.position === 'right') actual = await sha256Texto(actual + paso.hash);
    else return false;
  }
  return actual === raiz;
}

class NumeroJson {
  constructor(canonico) {
    this.canonico = canonico;
  }
}

function numeroCanonico(token) {
  if (!/[.eE]/.test(token)) return token === '-0' ? '0' : token;
  const numero = Number(token);
  if (!Number.isFinite(numero)) throw new RangeError('Número fuera del rango de un decimal.');
  if (Object.is(numero, -0)) return '-0.0';
  const [coeficiente, exponenteTexto] = numero.toExponential().split('e');
  const exponente = Number(exponenteTexto);
  // Python usa notación científica fuera de este intervalo y al menos dos dígitos de exponente.
  if (exponente < -4 || exponente >= 16) {
    const signo = exponente < 0 ? '-' : '+';
    return coeficiente + 'e' + signo + String(Math.abs(exponente)).padStart(2, '0');
  }
  const decimal = String(numero);
  return decimal.includes('.') ? decimal : decimal + '.0';
}

export function parsearDivulgacion(texto) {
  JSON.parse(texto); // Valida antes de transformar los números en cadenas para preservar su tipo.
  const tokens = /("(?:[^"\\]|\\.)*")([ \t\r\n]*:)?|(-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)/g;
  const marcado = texto.replace(tokens, (token, cadena, clave, numero) => {
    if (clave) return token;
    // Las cadenas originales también se marcan para que nunca se confundan con números.
    if (cadena) return '"\\u0001' + cadena.slice(1);
    return '"\\u0000' + numero + '"';
  });
  return JSON.parse(marcado, (_, valor) => {
    if (typeof valor !== 'string') return valor;
    return valor.charCodeAt(0) === 0 ? new NumeroJson(numeroCanonico(valor.slice(1))) : valor.slice(1);
  });
}

// Python ordena cadenas por puntos de código, incluso fuera del plano básico.
export function compararClavesUnicode(a, b) {
  const limite = Math.min(a.length, b.length);
  let i = 0;
  while (i < limite) {
    const puntoA = a.codePointAt(i);
    const puntoB = b.codePointAt(i);
    if (puntoA !== puntoB) return puntoA - puntoB;
    i += puntoA > 0xffff ? 2 : 1;
  }
  return a.length - b.length;
}

// json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
export function valorCanonico(v) {
  if (v instanceof NumeroJson) return v.canonico;
  if (Array.isArray(v)) return '[' + v.map(valorCanonico).join(',') + ']';
  if (v !== null && typeof v === 'object') {
    return '{' + Object.keys(v).sort(compararClavesUnicode)
      .map((k) => JSON.stringify(k) + ':' + valorCanonico(v[k])).join(',') + '}';
  }
  return JSON.stringify(v);
}

// hoja = sha256(bytes(sal) || nombre utf-8 || valor canónico utf-8), como commitment.field_leaf.
export async function fieldLeaf(nombre, valor, salHex) {
  const partes = [deHex(salHex), enc.encode(nombre), enc.encode(valorCanonico(valor))];
  const todo = new Uint8Array(partes.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of partes) { todo.set(p, o); o += p.length; }
  return sha256Hex(todo);
}

export async function verifyField(raiz, item) {
  try {
    return await verifyProof(await fieldLeaf(item.name, item.value, item.salt), item.proof, raiz);
  } catch (e) { return false; }
}
