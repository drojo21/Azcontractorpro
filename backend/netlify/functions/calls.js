import crypto from 'node:crypto';
import { gh, repoName, defaultBranch, readJson, writeJson } from '../../lib/github.js';

/**
 * calls.js — the back end of the phone call page (/admin/calls.html).
 *
 * Most newly licensed ROC contractors publish no email, so the email autopilot
 * parks them on the call list. This page is how Daniel works that list from his
 * phone: tap to call, tap to text the free demo from his own phone, tap what
 * happened.
 *
 *   GET  /api/calls   → crm/call-sheet.json (written by `crm.py call-sheet`)
 *                       plus the results already logged but not yet applied
 *   POST /api/calls   → { lead_id, outcome, email?, note? }
 *                       commits ONE new file, crm/calls/<time>-<lead>.json
 *
 * Each tap is its own new file, so two taps never race on the same blob and a
 * lead file is never written from here. `crm.py apply-calls` (run by
 * prospect.yml and at the start of every autopilot run) folds them into the
 * leads and deletes them. crm/ is outside deploy.yml's path filter, so these
 * commits never trigger a site build.
 *
 * Nothing here sends anything to anyone. Calls and texts go from Daniel's own
 * phone (tel: / sms: links on the page).
 *
 * Env: BUILDER_KEY || ACP_ADMIN_KEY (sent as x-builder-key), GITHUB_TOKEN, GITHUB_REPO
 */

export const OUTCOMES = ['no_answer', 'voicemail', 'texted', 'call_back', 'interested',
  'got_email', 'not_interested', 'wrong_number'];
const ID_RE = /^[a-z0-9][a-z0-9-]{1,79}$/;
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i;

const json = (status, obj) => new Response(JSON.stringify(obj), {
  status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
});

function keyOk(given, want) {
  const a = Buffer.from(String(given || '')), b = Buffer.from(String(want));
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}

async function pending() {
  const ref = await defaultBranch();
  try {
    const list = await gh(`/repos/${repoName()}/contents/crm/calls?ref=${encodeURIComponent(ref)}`);
    return (Array.isArray(list) ? list : [])
      .map((f) => f.name)
      .filter((n) => n.endsWith('.json'))
      .map((n) => {
        const m = n.match(/^(\d{8}T\d{6})-([a-z0-9-]+)-([a-z_]+)\.json$/);
        return m ? { at: m[1], lead_id: m[2], outcome: m[3] } : null;
      })
      .filter(Boolean);
  } catch (err) {
    if (err.status === 404) return [];
    throw err;
  }
}

export default async (req) => {
  const key = process.env.BUILDER_KEY || process.env.ACP_ADMIN_KEY;
  if (!key) return json(503, { error: 'No admin key configured (BUILDER_KEY or ACP_ADMIN_KEY)' });
  if (!keyOk(req.headers.get('x-builder-key'), key)) return json(401, { error: 'unauthorised' });

  try {
    if (req.method === 'GET') {
      const sheet = await readJson('crm/call-sheet.json');
      return json(200, { sheet: sheet ? sheet.data : { leads: [] }, pending: await pending() });
    }
    if (req.method !== 'POST') return json(405, { error: 'GET or POST' });

    let body;
    try { body = await req.json(); } catch { return json(400, { error: 'body must be JSON' }); }
    const lead = String(body.lead_id || '');
    const outcome = String(body.outcome || '');
    const email = String(body.email || '').trim();
    const note = String(body.note || '').replace(/\s+/g, ' ').trim().slice(0, 500);
    if (!ID_RE.test(lead)) return json(400, { error: 'bad lead_id' });
    if (!OUTCOMES.includes(outcome)) return json(400, { error: `outcome must be one of ${OUTCOMES.join(', ')}` });
    if (outcome === 'got_email' && !EMAIL_RE.test(email)) return json(400, { error: 'got_email needs a valid email' });

    const now = new Date();
    const stamp = now.toISOString().replace(/[-:]/g, '').slice(0, 15);
    const rand = crypto.randomBytes(2).toString('hex');
    const file = `crm/calls/${stamp}-${lead}-${outcome}.json`;
    const event = { lead_id: lead, outcome, email: outcome === 'got_email' ? email : '', note, at: now.toISOString(), id: rand };
    await writeJson(file, JSON.stringify(event, null, 2) + '\n', `call page: ${lead} ${outcome} [skip ci]`);
    return json(200, { ok: true, logged: event });
  } catch (err) {
    console.error('calls error', err);
    return json(err.status === 503 ? 503 : 502, { error: err.message });
  }
};

export const config = { path: '/api/calls' };
