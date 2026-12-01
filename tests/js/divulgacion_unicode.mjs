import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  crearPaqueteDivulgacion,
  prepararDivulgacion,
} from '../../dashboard/static/billetera-divulgacion.js';
import { parsearDivulgacion, valorCanonico } from '../../dashboard/static/compromiso.js';
import { verifyField } from '../../dashboard/static/kiosco.js';

const { registro, credencial, seleccionados, paqueteEmisor } = parsearDivulgacion(readFileSync(0, 'utf8'));
for (const campo of paqueteEmisor.revealed) {
  assert.equal(await verifyField(credencial.fields_root, campo), true,
    'El kiosco debe verificar la prueba generada por Python.');
}

const preparada = await prepararDivulgacion(registro, credencial);
const descarga = valorCanonico(crearPaqueteDivulgacion(preparada, seleccionados));
for (const campo of parsearDivulgacion(descarga).revealed) {
  assert.equal(await verifyField(credencial.fields_root, campo), true,
    'El kiosco debe verificar la prueba descargada por la billetera.');
}
process.stdout.write(descarga);
