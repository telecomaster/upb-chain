import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  crearPaqueteDivulgacion,
  prepararDivulgacion,
} from '../../dashboard/static/billetera-divulgacion.js';
import * as compromiso from '../../dashboard/static/compromiso.js';
import { verifyField } from '../../dashboard/static/kiosco.js';

const entrada = readFileSync(0, 'utf8');
assert.match(entrada, /"grade": 1[.]0/);
// Permite demostrar la regresión sobre la versión que todavía lee los números con JSON.parse.
const parsear = compromiso.parsearDivulgacion ?? JSON.parse;
const { registro, credencial } = parsear(entrada);
const preparada = await prepararDivulgacion(registro, credencial);

const paquete = crearPaqueteDivulgacion(preparada, ['grade']);
const texto = compromiso.valorCanonico(paquete);
assert.match(texto, /"value":1[.]0[},]/);
const verificar = async dato => {
  const { revealed: [campo] } = parsear(dato);
  return verifyField(credencial.fields_root, campo);
};
assert.equal(await verificar(texto), true);
assert.equal(await verificar(texto.replace('"value":1.0', '"value":1')), false);
assert.equal(await verificar(texto.replace('"value":1.0', '"value":1.5')), false);
const sal = JSON.parse(texto).revealed[0].salt;
const otraSal = (sal[0] === '0' ? '1' : '0') + sal.slice(1);
assert.equal(await verificar(texto.replace(sal, otraSal)), false);
await assert.rejects(prepararDivulgacion(parsear(entrada.replace('"grade": 1.0', '"grade": 1')).registro,
  credencial));

const anidado = compromiso.valorCanonico(crearPaqueteDivulgacion(preparada, ['metadata']));
assert.match(anidado, /"decimal":4[.]25,"entero":2,"real_integral":3[.]0/);
assert.equal(await verificar(anidado), true);
assert.equal(await verificar(anidado.replace('"entero":2', '"entero":2.0')), false);
assert.equal(await verificar(anidado.replace('"decimal":4.25', '"decimal":4.2')), false);
process.stdout.write(texto);
