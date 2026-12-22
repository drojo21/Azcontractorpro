/**
 * test-lead-form.mjs — the website lead form, offline.
 *
 *   node builder/test-lead-form.mjs
 *
 * Loads the real templates/lead-form.js with a small fake page and checks what a
 * visitor sees, and what gets sent, when each destination works or is down.
 */
import fs from 'node:fs';
import vm from 'node:vm';
import path from 'node:path';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';

const code = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), 'templates/lead-form.js'), 'utf8');
const SHEET = 'https://script.google.com/macros/s/TEST/exec';
const CRM = 'https://crm.test/api/public/leads/key';

function page({ crm, search = '', referrer = '', pathname = '/', store = {}, answers }) {
  const on = {}, sent = [], status = { setAttribute(k, v) { this[k] = v; } }, button = { textContent: 'Send', dataset: {} };
  const fields = ['name', 'phone', 'email', 'service', 'timeline', 'message', 'company_website'].map((name) => ({ name, value: '' }));
  const attrs = { 'data-endpoint': SHEET, 'data-client-id': 'c1', ...(crm && { 'data-crm-endpoint': CRM }) };
  const form = {
    dataset: {}, elements: fields, getAttribute: (k) => attrs[k] ?? null,
    querySelector: (s) => (s === '[data-acp-status]' ? status : button),
    addEventListener: (t, f) => { on[t] = f; }, dispatchEvent() {}, reset() { fields.forEach((f) => { f.value = ''; }); },
  };
  const ctx = {
    console, URLSearchParams, setTimeout, clearTimeout, crypto: globalThis.crypto, CustomEvent: class {}, navigator: { userAgent: 'test' },
    location: { search, pathname }, sessionStorage: { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } },
    document: { referrer, readyState: 'complete', querySelectorAll: () => [form], addEventListener() {} },
    fetch: async (url, opts) => {
      const which = url === SHEET ? 'sheet' : 'crm';
      sent.push({ which, opts, data: which === 'sheet' ? JSON.parse(opts.body) : Object.fromEntries(opts.body) });
      const a = answers[which];
      if (a === 'down') throw new TypeError('Failed to fetch');
      if (a === 'html') return { json: async () => { throw new SyntaxError('not json'); } };
      return { json: async () => a };
    },
  };
  ctx.window = ctx;
  vm.runInNewContext(code, ctx);
  return {
    sent, status, form, store,
    fill(v) { fields.forEach((f) => { if (v[f.name] !== undefined) f.value = v[f.name]; }); on.input?.(); },
    async submit() { on.submit({ preventDefault() {} }); await new Promise((r) => setTimeout(r, 10)); return status['data-state']; },
  };
}
const OK = { ok: true, id: '1' };
const lead = { name: 'Maria', phone: '5205550101', service: 'Turf', timeline: 'Within a month', message: '20x30' };

// Without a CRM address nothing changes: one send, to the sheet, as text/plain.
let p = page({ answers: { sheet: OK } });
p.fill(lead);
assert.equal(await p.submit(), 'success');
assert.deepEqual(p.sent.map((s) => s.which), ['sheet']);
assert.equal(p.sent[0].opts.headers['Content-Type'], 'text/plain;charset=utf-8');
assert.equal(p.sent[0].data.message, '20x30\nTimeline: Within a month', 'the timeline answer reaches the sheet');

// Both destinations get the same words and the same id.
p = page({ crm: true, answers: { sheet: OK, crm: OK } });
p.fill(lead);
assert.equal(await p.submit(), 'success');
const [a, b] = p.sent.map((s) => s.data);
for (const k of ['name', 'phone', 'service', 'message', 'submission_id', 'page', 'source']) assert.equal(a[k], b[k], k);
assert.equal(p.sent[1].opts.headers, undefined, 'no custom headers, so no preflight');

// Either one alone is enough; the visitor is told to call only when both fail.
for (const [answers, want] of [
  [{ sheet: 'html', crm: OK }, 'success'], [{ sheet: OK, crm: 'down' }, 'success'],
  [{ sheet: OK, crm: { error: 'busy' } }, 'success'], [{ sheet: 'html', crm: 'down' }, 'error'],
  [{ sheet: { ok: false, error: 'unknown client_id' }, crm: 'down' }, 'error'],
]) {
  p = page({ crm: true, answers });
  p.fill(lead);
  assert.equal(await p.submit(), want, JSON.stringify(answers));
}

// Trying again keeps the id; changing an answer makes a new one.
p = page({ crm: true, answers: { sheet: 'down', crm: 'down' } });
p.fill(lead);
await p.submit(); await p.submit();
assert.equal(p.sent[0].data.submission_id, p.sent[2].data.submission_id);
p.fill({ message: '30x40' });
await p.submit();
assert.notEqual(p.sent[0].data.submission_id, p.sent[4].data.submission_id);

// The ad that brought them is still known two pages later.
const store = {};
page({ store, search: '?utm_source=facebook', referrer: 'https://l.facebook.com/', answers: {} });
p = page({ store, pathname: '/gallery/', referrer: 'https://luisrojosmasonry.com/', answers: { sheet: OK } });
p.fill(lead);
await p.submit();
assert.equal(p.sent[0].data.page, '/gallery/?utm_source=facebook');
assert.equal(p.sent[0].data.source, 'https://l.facebook.com/');

console.log('lead form: all checks passed');
