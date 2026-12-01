import { addressFromPublicKey, buildSignedTx, normalizePrivateKey, publicKeyHex, toHex, fromHex } from './wallet-core.js';
import { sha256 } from './vendor/noble-secp256k1.bundle.js';

const utf8 = new TextEncoder();
const addressPattern = /^UPB[0-9A-F]{32}$/;
const kindLabels = {
  CERTIFICATION: 'Certificación', DEGREE: 'Título de grado', POSTGRADE: 'Posgrado',
  TRANSCRIPT: 'Historial académico', AWARD: 'Reconocimiento',
};
const statusLabels = {
  CONFIRMED: 'Válida', PENDING: 'Emisión pendiente', EXPIRED: 'Expirada', REVOKED: 'Revocada',
};
const eventLabels = {
  ISSUED: 'Emisión confirmada', ISSUE_PENDING: 'Emisión pendiente de confirmación',
  REVOKED: 'Revocación confirmada', REVOKE_PENDING: 'Revocación pendiente de confirmación',
};

export function prepararEmision(issuer, values, salt = toHex(crypto.getRandomValues(new Uint8Array(16)))) {
  const { holder, recipient, kind, date, degree, program } = values;
  if (!addressPattern.test(recipient)) throw new Error('La dirección del titular debe empezar con UPB y tener 32 caracteres hexadecimales en mayúsculas.');
  if (!holder || !degree || !program || !Object.hasOwn(kindLabels, kind) || !/^\d{4}-\d{2}-\d{2}$/.test(date)) {
    throw new Error('Revisa los datos de la credencial.');
  }
  // Un único campo privado: su hoja es también la raíz del árbol Merkle.
  // commitment.py codifica una cadena como JSON compacto en UTF-8.
  const input = utf8.encode('student_name' + JSON.stringify(holder));
  const bytes = new Uint8Array(16 + input.length);
  bytes.set(fromHex(salt));
  bytes.set(input, 16);
  const fieldsRoot = toHex(sha256(bytes));
  const credentialId = toHex(sha256(utf8.encode(issuer + recipient + degree + date))).slice(0, 32);
  return {
    transaction: { type: 'CREDENTIAL_ISSUE', recipient, payload: { degree, program, issue_date: date, credential_type: kind, fields_root: fieldsRoot } },
    record: { credential_id: credentialId, fields: { student_name: holder }, salts: { student_name: salt }, fields_root: fieldsRoot },
  };
}

function statusOf(record) {
  return record.pending_revocation ? 'Revocación pendiente' : (statusLabels[record.status] || 'Estado desconocido');
}

function textoParaBuscar(valor) {
  return String(valor).trim().toLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
}

export function filtrarFilas(filas, consulta, estado) {
  const texto = textoParaBuscar(consulta);
  let visibles = 0;
  for (const fila of filas) {
    const { title, id, state } = fila.dataset;
    fila.hidden = (estado !== '' && state !== estado) || !(title.includes(texto) || id.includes(texto));
    if (!fila.hidden) visibles++;
  }
  return visibles;
}

class ErrorApi extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function api(path, body, signal) {
  const response = await fetch(path, body === undefined ? { cache: 'no-store', signal } : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const message = typeof data?.detail === 'string' ? data.detail : 'No se pudo completar la operación (HTTP ' + response.status + ').';
    throw new ErrorApi(message, response.status);
  }
  return response.json();
}

function element(tag, value, className) {
  const node = document.createElement(tag);
  node.textContent = value;
  if (className) node.className = className;
  return node;
}

function initIssuer() {
  const el = name => document.getElementById('issuer-' + name);
  let session = null;
  let activeRequest = null;
  let selected = null;
  let draft = null;
  let privateRecord = null;
  let detailsButton = null;
  const rows = el('list');
  const search = el('search');
  const statusFilter = el('status-filter');
  const issue = el('issue');
  const error = el('error');

  async function run(action) {
    if (activeRequest) return;
    const controller = new AbortController();
    activeRequest = controller;
    error.hidden = true;
    const buttons = [...document.querySelectorAll('button:enabled')];
    buttons.forEach(button => { button.disabled = true; });
    try {
      await action();
    } catch (failure) {
      if (controller.signal.aborted) return;
      error.textContent = failure.message;
      error.hidden = false;
      error.scrollIntoView?.({ block: 'nearest' });
    } finally {
      buttons.forEach(button => { button.disabled = false; });
      activeRequest = null;
    }
  }

  async function request(path, body) {
    const signal = activeRequest.signal;
    signal.throwIfAborted();
    const data = await api(path, body, signal);
    signal.throwIfAborted();
    return data;
  }

  function view(name) {
    el('unlock-panel').hidden = name !== 'unlock';
    el('records').hidden = name !== 'records';
    el('create').hidden = name !== 'create';
    el('nav').hidden = !session;
    el('lock').hidden = !session;
    el('nav-records').removeAttribute('aria-current');
    el('nav-new').removeAttribute('aria-current');
    if (session) el(name === 'create' ? 'nav-new' : 'nav-records').setAttribute('aria-current', 'page');
  }

  function clearDraft() {
    draft = null;
    issue.reset();
    issue.hidden = false;
    el('review').hidden = true;
    el('review-title').textContent = '';
    el('review-recipient').textContent = '';
    el('review-facts').replaceChildren();
  }

  function clearPrivateRecord() {
    privateRecord = null;
    el('private-record').hidden = true;
    el('submitted-id').textContent = '';
  }

  function closeDetail() {
    selected = null;
    el('detail').hidden = true;
    el('revoke-form').hidden = true;
    el('revoke-form').reset();
    el('history').replaceChildren();
    el('links').replaceChildren();
  }

  function signOut() {
    activeRequest?.abort();
    session = null;
    rows.replaceChildren();
    search.value = '';
    statusFilter.value = '';
    el('address').textContent = '';
    el('list-status').textContent = '';
    el('key').value = '';
    error.textContent = '';
    error.hidden = true;
    detailsButton = null;
    clearDraft();
    clearPrivateRecord();
    closeDetail();
    view('unlock');
    el('key').focus();
  }

  function filterList() {
    const visible = filtrarFilas(rows.children, search.value, statusFilter.value);
    const total = rows.children.length;
    const noun = total === 1 ? 'credencial' : 'credenciales';
    let message = `${total} ${noun}`;
    if (search.value.trim() || statusFilter.value) message = `${visible} de ${total} ${noun}`;
    if (!total) message = 'Este emisor aún no tiene credenciales.';
    el('list-status').textContent = message;
  }

  function showList(data) {
    rows.replaceChildren(...data.credentials.slice().reverse().map(record => {
      const row = element('li', '', 'record-row');
      row.dataset.title = textoParaBuscar(record.degree || 'Emisión sin confirmar');
      row.dataset.id = record.credential_id.toLowerCase();
      row.dataset.state = record.pending_revocation ? 'REVOKE_PENDING' : record.status;
      const identity = element('div', '');
      identity.append(element('strong', record.degree || 'Emisión sin confirmar'), element('small', record.credential_id));
      const status = element('span', statusOf(record), 'status');
      status.dataset.state = record.pending_revocation ? 'PENDING' : record.status;
      const date = element('span', record.issue_date || '—', 'date');
      const open = element('button', 'Abrir');
      open.type = 'button';
      open.setAttribute('aria-label', 'Abrir ' + (record.degree || record.credential_id));
      open.addEventListener('click', () => {
        detailsButton = open;
        run(() => openDetail(record.credential_id));
      });
      row.append(identity, status, date, open);
      return row;
    }));
    filterList();
  }

  async function loadList() {
    showList(await request('/credentials/issuer/' + session.address));
  }

  function renderDetail(record) {
    selected = record;
    el('detail').hidden = false;
    el('detail-id').textContent = record.credential_id;
    el('detail-title').textContent = record.degree || 'Emisión sin confirmar';
    el('detail-status').textContent = statusOf(record);
    el('history').replaceChildren(...record.events.map(event => element('li',
      (eventLabels[event.event] || event.event)
      + (event.block === null ? '' : ' · Bloque ' + event.block)
      + (event.reason ? ' · ' + event.reason : '')
    )));
    el('links').replaceChildren();
    const id = encodeURIComponent(record.credential_id);
    const links = [['Ver resultado público', '/verify/' + id]];
    if (record.block_index !== null) {
      links.push(['Código QR', '/credentials/' + id + '/qr'], ['Paquete verificable', '/credentials/' + id + '/diploma']);
    }
    for (const [label, href] of links) {
      const link = element('a', label);
      link.href = href;
      link.target = '_blank';
      link.rel = 'noopener';
      el('links').append(link);
    }
    el('revoke-form').hidden = true;
    el('revoke-form').reset();
    el('revoke').hidden = record.issuer_address !== session.address || record.block_index === null
      || record.status === 'REVOKED' || record.pending_revocation;
    el('detail-title').focus();
  }

  async function openDetail(id) {
    renderDetail(await request('/credentials/' + encodeURIComponent(id) + '/history'));
  }

  async function firmar(fields, anterior) {
    const signal = activeRequest.signal;
    const account = await request('/accounts/' + session.address);
    if (anterior && anterior.nonce === account.next_nonce) return anterior;
    const firmada = await buildSignedTx(session.key, { ...fields, nonce: account.next_nonce });
    signal.throwIfAborted();
    return firmada;
  }

  async function signAndSend(fields) {
    return request('/transactions', await firmar(fields));
  }

  async function consultarEmision(emision) {
    let historial;
    try {
      historial = await request('/credentials/' + encodeURIComponent(emision.record.credential_id) + '/history');
    } catch (failure) {
      if (failure.status === 404) return null;
      throw new Error('No se pudo consultar la emisión. Vuelve a pulsar «Firmar y emitir» para reintentar.');
    }
    if (historial?.credential_id !== emision.record.credential_id || !emision.intentos.has(historial.tx_id)) {
      throw new Error('El historial muestra otra emisión para este ID. El registro privado sigue en el borrador.');
    }
    // El resumen pendiente no incluye la raíz. El ID firmado ya compromete toda la transacción.
    if (historial.status === 'PENDING' && historial.block_index === null) return 'Pendiente de confirmación';
    if (['CONFIRMED', 'EXPIRED', 'REVOKED'].includes(historial.status) &&
        Number.isSafeInteger(historial.block_index) && historial.block_index > 0 &&
        historial.fields_root === emision.record.fields_root) return 'Emisión confirmada';
    throw new Error('El historial aún no permite comprobar la emisión. Vuelve a pulsar «Firmar y emitir» para reintentar.');
  }

  async function enviarEmision(emision) {
    if (emision.intentos.size) {
      const estado = await consultarEmision(emision);
      if (estado) return estado;
    }
    const signal = activeRequest.signal;
    emision.firmada = await firmar(emision.transaction, emision.firmada);
    signal.throwIfAborted();
    // Si cambió el nonce, un intento anterior aún puede aparecer en el historial.
    emision.intentos.add(emision.firmada.tx_id);
    let fallo;
    try {
      const recibo = await request('/transactions', emision.firmada);
      if (recibo?.tx_id === emision.firmada.tx_id && recibo.status === 'pending') return 'Pendiente de confirmación';
    } catch (failure) {
      signal.throwIfAborted();
      fallo = failure;
    }
    const estado = await consultarEmision(emision);
    if (estado) return estado;
    // El nodo rechazó la firma y su historial no muestra la emisión. El próximo
    // intento puede renovar la firma, sin dejar de comprobar los intentos previos.
    if (fallo instanceof ErrorApi && fallo.status === 400) emision.firmada = null;
    if (fallo instanceof ErrorApi && fallo.status < 500) throw fallo;
    throw new Error('El nodo aún no muestra la emisión. Vuelve a pulsar «Firmar y emitir» para reintentar.');
  }

  function showCreate() {
    if (activeRequest) return;
    error.hidden = true;
    if (privateRecord) {
      el('private-title').focus();
      return;
    }
    clearDraft();
    const today = new Date();
    const two = n => String(n).padStart(2, '0');
    issue.elements.date.value = `${today.getFullYear()}-${two(today.getMonth() + 1)}-${two(today.getDate())}`;
    closeDetail();
    view('create');
    el('create-heading').focus();
  }

  function showRecords() {
    if (activeRequest) return;
    clearDraft();
    error.hidden = true;
    view('records');
    el('records-heading').focus();
  }

  el('unlock').addEventListener('submit', event => {
    event.preventDefault();
    run(async () => {
      const input = el('key');
      let key;
      try {
        key = normalizePrivateKey(input.value);
      } finally {
        input.value = '';
      }
      if (!globalThis.crypto?.subtle) throw new Error('La firma local requiere HTTPS o una conexión a localhost.');
      const address = addressFromPublicKey(publicKeyHex(key));
      const registration = await request('/issuers/' + address + '/budget');
      if (!registration.is_issuer) throw new Error('Esta llave no corresponde a un emisor registrado.');
      const credentials = await request('/credentials/issuer/' + address);
      session = { key, address };
      el('address').textContent = address;
      showList(credentials);
      view('records');
      el('records-heading').focus();
    });
  });
  el('lock').addEventListener('click', () => { if (!activeRequest) signOut(); });
  search.addEventListener('input', filterList);
  statusFilter.addEventListener('change', filterList);
  el('new').addEventListener('click', showCreate);
  el('nav-new').addEventListener('click', showCreate);
  el('nav-records').addEventListener('click', showRecords);
  el('issue-cancel').addEventListener('click', showRecords);
  el('refresh').addEventListener('click', () => run(async () => {
    await loadList();
    if (selected) await openDetail(selected.credential_id);
  }));
  el('detail-close').addEventListener('click', () => {
    closeDetail();
    (detailsButton?.isConnected && !detailsButton.closest('[hidden]') ? detailsButton : search).focus();
  });
  el('revoke').addEventListener('click', () => {
    el('revoke').hidden = true;
    el('revoke-form').hidden = false;
    el('reason').focus();
  });
  el('revoke-cancel').addEventListener('click', () => {
    el('revoke-form').hidden = true;
    el('revoke-form').reset();
    el('revoke').hidden = false;
    el('revoke').focus();
  });
  el('revoke-form').addEventListener('submit', event => {
    event.preventDefault();
    run(async () => {
      const reason = el('reason').value.trim();
      if (!reason || !selected) throw new Error('Indica el motivo de revocación.');
      await signAndSend({ type: 'CREDENTIAL_REVOKE', recipient: 'CREDENTIAL_CONTRACT', payload: { credential_id: selected.credential_id, reason } });
      renderDetail({ ...selected, pending_revocation: true, events: [...selected.events, { event: 'REVOKE_PENDING', block: null }] });
      await loadList();
    });
  });
  issue.addEventListener('submit', event => {
    event.preventDefault();
    run(async () => {
      const values = Object.fromEntries([...new FormData(issue)].map(([name, value]) => [name, value.trim()]));
      draft = { ...prepararEmision(session.address, values), firmada: null, intentos: new Set() };
      el('review-title').textContent = values.degree;
      el('review-recipient').textContent = 'Dirección del titular que se incluirá en la transacción: ' + values.recipient;
      const facts = [['Tipo', kindLabels[values.kind]], ['Programa', values.program], ['Fecha de emisión', values.date]];
      el('review-facts').replaceChildren(...facts.map(([label, value]) => {
        const fact = element('div', '');
        fact.append(element('dt', label), element('dd', value));
        return fact;
      }));
      issue.hidden = true;
      el('review').hidden = false;
      el('review-title').focus();
    });
  });
  el('issue-back').addEventListener('click', () => {
    draft = null;
    el('review').hidden = true;
    issue.hidden = false;
    issue.elements.holder.focus();
  });
  const confirmarEmision = el('issue-confirm');
  confirmarEmision.addEventListener('click', async () => {
    await run(async () => {
      if (!draft) return;
      const emision = draft;
      const signal = activeRequest.signal;
      const estado = await enviarEmision(emision);
      signal.throwIfAborted();
      privateRecord = emision.record;
      el('submitted-id').textContent = estado + ' · ' + privateRecord.credential_id;
      clearDraft();
      view('records');
      el('private-record').hidden = false;
      el('private-title').focus();
      await loadList();
    });
    if (draft && !activeRequest && !el('review').hidden) confirmarEmision.focus();
  });
  el('download').addEventListener('click', () => {
    if (!privateRecord) return;
    const blob = new Blob([JSON.stringify(privateRecord, null, 2) + '\n'], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = element('a', '');
    link.href = url;
    link.download = 'upb-registro-privado-' + privateRecord.credential_id + '.json';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  el('private-close').addEventListener('click', () => {
    clearPrivateRecord();
    el('records-heading').focus();
  });
  window.addEventListener('pagehide', signOut);
}

if (typeof document !== 'undefined') initIssuer();
