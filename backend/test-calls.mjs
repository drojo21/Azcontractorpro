/**
 * test-calls.mjs — /api/calls (the phone call page's back end), offline.
 *
 *   node test-calls.mjs
 *
 * GitHub is an in-memory contents API.
 */
import assert from 'node:assert/strict';

process.env.GITHUB_TOKEN = 'gh-test';
process.env.GITHUB_REPO = 'drojo21/Azcontractorpro';
process.env.BUILDER_KEY = 'builder-key';

const files = new Map();
files.set('crm/call-sheet.json', JSON.stringify({ generated_at: '2026-12-19T00:00:00Z', leads: [{ id: 'stoneco-llc', business: 'StoneCo LLC', phone: '(520) 668-8045' }] }));

globalThis.fetch = async (url, opts = {}) => {
  const u = new URL(url);
  const ok = (body, status = 200) => new Response(JSON.stringify(body), { status });
  if (u.pathname === '/repos/drojo21/Azcontractorpro') return ok({ default_branch: 'Main1' });
  const m = u.pathname.match(/^\/repos\/drojo21\/Azcontractorpro\/contents\/(.+)$/);
  if (!m) return ok({ message: 'nope' }, 404);
  const p = decodeURIComponent(m[1]);
  if ((opts.method || 'GET') === 'GET') {
    if (files.has(p)) return ok({ sha: 'sha-' + p, content: Buffer.from(files.get(p)).toString('base64') });
    const kids = [...files.keys()].filter((k) => k.startsWith(p + '/')).map((k) => ({ name: k.slice(p.length + 1) }));
    return kids.length ? ok(kids) : ok({ message: 'Not Found' }, 404);
  }
  const body = JSON.parse(opts.body);
  assert.equal(body.branch, 'Main1');
  if (files.has(p) && !body.sha) return ok({ message: 'sha wasn\'t supplied' }, 422);
  files.set(p, Buffer.from(body.content, 'base64').toString('utf8'));
  return ok({ commit: { sha: 'c1' } }, 201);
};

const { default: handler } = await import('./netlify/functions/calls.js');
const req = (method, body, key = 'builder-key') => handler(new Request('https://x/api/calls', {
  method, headers: { 'x-builder-key': key, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined,
}));

let pass = 0;
const t = async (name, fn) => { await fn(); pass++; console.log('  ✓', name); };

await t('wrong key → 401', async () => { assert.equal((await req('GET', null, 'nope')).status, 401); });
await t('GET returns the sheet and no pending', async () => {
  const d = await (await req('GET')).json();
  assert.equal(d.sheet.leads[0].id, 'stoneco-llc');
  assert.deepEqual(d.pending, []);
});
await t('bad outcome → 400', async () => { assert.equal((await req('POST', { lead_id: 'stoneco-llc', outcome: 'maybe' })).status, 400); });
await t('bad lead id → 400', async () => { assert.equal((await req('POST', { lead_id: '../x', outcome: 'no_answer' })).status, 400); });
await t('got_email without email → 400', async () => { assert.equal((await req('POST', { lead_id: 'stoneco-llc', outcome: 'got_email' })).status, 400); });
await t('POST commits one new file under crm/calls/', async () => {
  const r = await req('POST', { lead_id: 'stoneco-llc', outcome: 'got_email', email: 'isaac@stoneco.com', note: '  wants   his domain ' });
  assert.equal(r.status, 200);
  const k = [...files.keys()].find((x) => x.startsWith('crm/calls/'));
  assert.match(k, /^crm\/calls\/\d{8}T\d{6}-stoneco-llc-got_email\.json$/);
  const ev = JSON.parse(files.get(k));
  assert.equal(ev.email, 'isaac@stoneco.com');
  assert.equal(ev.note, 'wants his domain');
});
await t('GET then shows it as pending', async () => {
  const d = await (await req('GET')).json();
  assert.equal(d.pending.length, 1);
  assert.equal(d.pending[0].lead_id, 'stoneco-llc');
  assert.equal(d.pending[0].outcome, 'got_email');
});
await t('email is dropped for non-email outcomes', async () => {
  await req('POST', { lead_id: 'wire-electric-llc', outcome: 'interested', email: 'x@y.com' });
  const k = [...files.keys()].find((x) => x.includes('wire-electric-llc'));
  assert.equal(JSON.parse(files.get(k)).email, '');
});

console.log(`\n${pass} passed, 0 failed`);
