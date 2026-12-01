import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  crearPaqueteDivulgacion,
  prepararDivulgacion,
} from '../../dashboard/static/billetera-divulgacion.js';
import { verifyField } from '../../dashboard/static/kiosco.js';

const { registro, credencial } = JSON.parse(readFileSync(0, 'utf8'));

const preparada = await prepararDivulgacion(registro, credencial);
assert.deepEqual(new Set(preparada.campos), new Set(Object.keys(registro.fields)));
assert.throws(() => crearPaqueteDivulgacion(preparada, ['campo-inexistente']));

const alterado = { ...registro, fields: { ...registro.fields, student_name: 'Valor alterado' } };
await assert.rejects(prepararDivulgacion(alterado, credencial));
await assert.rejects(prepararDivulgacion(registro, { ...credencial, fields_root: '0'.repeat(64) }));
await assert.rejects(prepararDivulgacion(registro, { ...credencial, credential_id: '0'.repeat(32) }));
await assert.rejects(prepararDivulgacion({
  ...registro,
  salts: { ...registro.salts, student_name: 'sal-invalida' },
}, credencial));

const paquete = crearPaqueteDivulgacion(preparada, ['grade']);
assert.deepEqual(Object.keys(paquete).sort(), ['fields_root', 'revealed']);
assert.equal(paquete.revealed.length, 1);
assert.equal(await verifyField(credencial.fields_root, paquete.revealed[0]), true);
assert.equal(await verifyField(credencial.fields_root, { ...paquete.revealed[0], value: 94.5 }), false);
process.stdout.write(JSON.stringify(paquete));
