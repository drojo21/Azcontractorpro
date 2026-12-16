/**
 * test-basic-tier.mjs — the $25/mo website: first + last month at checkout,
 * last month spent at cancellation, outreach lead marked paid in the repo.
 *
 *   node --experimental-test-module-mocks test-basic-tier.mjs
 *
 * Stripe and GitHub are faked; webhook signatures are real.
 */

import { mock } from 'node:test';
import assert from 'node:assert/strict';
import Stripe from 'stripe';

process.env.STRIPE_SECRET_KEY = 'sk_test_dummy';
process.env.STRIPE_WEBHOOK_SECRET = 'whsec_test_platform';
process.env.ROUTER_KEY = 'router-secret';
process.env.LEAD_SHEET_URL = 'https://script.google.com/macros/s/x/exec';
process.env.SALES_SITE_URL = 'https://azcontractorpro.net';
process.env.GITHUB_TOKEN = 'ghp_test';
process.env.GITHUB_REPO = 'drojo21/Azcontractorpro';
process.env.BASE_BRANCH = 'Main1';

const blobs = new Map();
mock.module('@netlify/blobs', {
  namedExports: {
    getStore: ({ name }) => ({
      get: async (k) => { const v = blobs.get(`${name}/${k}`); return v === undefined ? null : JSON.parse(v); },
      set: async (k, v) => { blobs.set(`${name}/${k}`, JSON.stringify(v)); },
      setJSON: async (k, v) => { blobs.set(`${name}/${k}`, JSON.stringify(v)); },
      list: async () => ({ blobs: [] }),
    }),
  },
});

/* ---------------------------------------------- router + GitHub (fetch) */
const routerPosts = [];
const repo = new Map(); // path -> { sha, text }
const commits = [];
globalThis.fetch = async (url, opts = {}) => {
  const u = String(url);
  if (u.startsWith('https://script.google.com/')) {
    routerPosts.push(JSON.parse(opts.body));
    return new Response('{"ok":true}');
  }
  const m = /^https:\/\/api\.github\.com\/repos\/drojo21\/Azcontractorpro\/contents\/([^?]+)/.exec(u);
  if (m) {
    const path = decodeURIComponent(m[1]);
    if ((opts.method || 'GET') === 'GET') {
      const f = repo.get(path);
      if (!f) return new Response('{"message":"Not Found"}', { status: 404 });
      return Response.json({ sha: f.sha, content: Buffer.from(f.text).toString('base64') });
    }
    const body = JSON.parse(opts.body);
    const cur = repo.get(path);
    if (cur && body.sha !== cur.sha) return new Response('{"message":"conflict"}', { status: 409 });
    const sha = 'sha' + (commits.length + 1);
    repo.set(path, { sha, text: Buffer.from(body.content, 'base64').toString('utf8') });
    commits.push({ path, message: body.message });
    return Response.json({ commit: { sha: 'c' + commits.length } });
  }
  throw new Error('unexpected fetch ' + u);
};

/* ---------------------------------------------------------- fake Stripe */
const real = new Stripe('sk_test_dummy');
const calls = [];
const PRICES = [
  { id: 'price_basic_setup', lookup_key: 'acp_basic_setup', unit_amount: 2500, currency: 'usd', recurring: null },
  { id: 'price_basic_monthly', lookup_key: 'acp_basic_monthly', unit_amount: 2500, currency: 'usd', recurring: { interval: 'month' } },
];
const fake = {
  webhooks: real.webhooks,
  prices: { list: async (p) => ({ data: PRICES.filter((x) => p.lookup_keys.includes(x.lookup_key)) }) },
  checkout: { sessions: { create: async (p) => { calls.push(['checkout', p]); return { id: 'cs_b', url: 'https://checkout.stripe.com/c/pay/cs_b' }; } } },
  subscriptions: { update: async (id, p) => { calls.push(['sub.update', id, p]); return { id, ...p }; } },
  customers: { createBalanceTransaction: async (cus, p, o) => { calls.push(['balance', cus, p, o]); return { id: 'cbtxn_1' }; } },
};

const lib = await import('./lib/stripe.js');
lib.setStripeForTests(fake);
const checkout = (await import('./netlify/functions/checkout.js')).default;
const whMod = await import('./netlify/functions/stripe-webhook.js');
const webhook = whMod.default;

const of = (name) => calls.filter((c) => c[0] === name);
let passed = 0;
async function test(name, fn) {
  try { await fn(); passed++; console.log('  ✓', name); }
  catch (err) { console.error('  ✗', name, '\n   ', err.stack); process.exitCode = 1; }
}
function signed(event) {
  const payload = JSON.stringify(event);
  const header = real.webhooks.generateTestHeaderString({ payload, secret: process.env.STRIPE_WEBHOOK_SECRET });
  return new Request('https://x/api/stripe-webhook', { method: 'POST', body: payload, headers: { 'stripe-signature': header } });
}

console.log('\n$25 basic tier');

await test('checkout: first month + last month today, no trial, honest wording', async () => {
  const res = await checkout(new Request('https://x/api/checkout?tier=basic&client=tucson-taco-shop'));
  assert.equal(res.status, 303);
  const p = of('checkout').at(-1)[1];
  assert.deepEqual(p.line_items.map((l) => l.price), ['price_basic_monthly', 'price_basic_setup']);
  assert.equal(p.subscription_data.trial_period_days, undefined, 'basic never gets the 14-day delay');
  assert.equal(p.client_reference_id, 'tucson-taco-shop');
  assert.match(p.custom_text.submit.message, /first month and your last month \(\$25 each\)/);
  assert.ok(p.custom_text.submit.message.length < 1200, 'Stripe caps custom_text at 1200 chars');
});

await test('addOneMonth clamps month ends', () => {
  const d = (s) => Math.floor(Date.parse(s) / 1000);
  assert.equal(whMod.addOneMonth(d('2027-01-31T17:00:00Z')), d('2027-02-28T17:00:00Z'));
  assert.equal(whMod.addOneMonth(d('2026-12-15T00:00:00Z')), d('2027-01-15T00:00:00Z'));
});

repo.set('crm/leads/tucson-taco-shop.json', {
  sha: 'sha0',
  text: JSON.stringify({ id: 'tucson-taco-shop', source: 'maps', status: 'contacted', history: [] }),
});

await test('checkout completed for an outreach lead → crm lead committed as paid, maps source passed on', async () => {
  await webhook(signed({
    id: 'evt_b1', type: 'checkout.session.completed', created: 1791650000, livemode: false,
    data: { object: {
      id: 'cs_b', mode: 'subscription', payment_status: 'paid', amount_total: 5000,
      client_reference_id: 'tucson-taco-shop', customer: 'cus_b', subscription: 'sub_b',
      metadata: { tier: 'basic', client_id: 'tucson-taco-shop', business_name: 'Tucson Taco Shop', source: 'demo' },
      customer_details: { email: 'owner@tacoshop.example', name: 'Ana', phone: '+15205550100' },
    } },
  }));
  const lead = JSON.parse(repo.get('crm/leads/tucson-taco-shop.json').text);
  assert.equal(lead.status, 'paid');
  assert.equal(lead.paid.tier, 'basic');
  assert.equal(lead.paid.amount, 50);
  assert.equal(lead.paid.email, 'owner@tacoshop.example');
  const post = routerPosts.find((p) => p.kind === 'new_customer');
  assert.equal(post.outreach_lead, true);
  assert.equal(post.outreach_source, 'maps');
});

const end = Math.floor(Date.parse('2027-03-10T12:00:00Z') / 1000);
const sub = (over) => ({
  id: 'sub_b', customer: 'cus_b', status: 'active', metadata: { tier: 'basic', client_id: 'tucson-taco-shop' },
  items: { data: [{ price: { lookup_key: 'acp_basic_monthly', recurring: { interval: 'month' } }, current_period_end: end }] },
  cancel_at_period_end: false, cancel_at: null, ...over,
});

await test('cancel at period end → one more month, $25 credit, Daniel told', async () => {
  await webhook(signed({ id: 'evt_b2', type: 'customer.subscription.updated', created: 1, livemode: false,
    data: { object: sub({ cancel_at_period_end: true }) } }));
  const u = of('sub.update').at(-1);
  assert.equal(u[1], 'sub_b');
  assert.equal(u[2].cancel_at, Math.floor(Date.parse('2027-04-10T12:00:00Z') / 1000));
  assert.equal(u[2].proration_behavior, 'none');
  const b = of('balance').at(-1);
  assert.equal(b[2].amount, -2500);
  assert.ok(b[3].idempotencyKey);
  const note = routerPosts.find((p) => p.kind === 'cancel_scheduled');
  assert.match(note.note, /prepaid last month applied: site stays up until 2027-04-10/);
});

await test('our own update echoing back does not credit twice', async () => {
  const before = of('balance').length;
  await webhook(signed({ id: 'evt_b3', type: 'customer.subscription.updated', created: 2, livemode: false,
    data: { object: sub({ cancel_at: Math.floor(Date.parse('2027-04-10T12:00:00Z') / 1000) }) } }));
  assert.equal(of('balance').length, before);
});

await test('they un-cancel → credit reversed, can be re-applied later', async () => {
  await webhook(signed({ id: 'evt_b4', type: 'customer.subscription.updated', created: 3, livemode: false,
    data: { object: sub({}) } }));
  const b = of('balance').at(-1);
  assert.equal(b[2].amount, 2500);
  assert.ok(routerPosts.some((p) => p.kind === 'billing_note' && /reversed/.test(p.note)));
  // cancel again → a new credit with a NEW idempotency key
  await webhook(signed({ id: 'evt_b5', type: 'customer.subscription.updated', created: 4, livemode: false,
    data: { object: sub({ cancel_at_period_end: true }) } }));
  const credits = of('balance').filter((c) => c[2].amount === -2500);
  assert.equal(credits.length, 2);
  assert.notEqual(credits[0][3].idempotencyKey, credits[1][3].idempotencyKey);
});

await test('ended without using it → refund reminder for Daniel', async () => {
  blobs.delete('acp-stripe/lastmonth:sub_x');
  await webhook(signed({ id: 'evt_b6', type: 'customer.subscription.deleted', created: 5, livemode: false,
    data: { object: sub({ id: 'sub_x', status: 'canceled' }) } }));
  const p = routerPosts.find((x) => x.kind === 'canceled' && x.subscription_id === 'sub_x');
  assert.match(p.note, /refund \$25 by hand/);
});

await test('older tiers are untouched by the last-month logic', async () => {
  const before = of('sub.update').length;
  const r = await whMod.applyPrepaidLastMonth(sub({ cancel_at_period_end: true }), 'pro');
  assert.equal(r, null);
  assert.equal(of('sub.update').length, before);
});

console.log(`\n${passed} passed`);
