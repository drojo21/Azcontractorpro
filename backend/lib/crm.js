/**
 * crm.js — the outbound sales CRM lives in the repo as crm/leads/<id>.json.
 *
 * The Claude sales autopilot (docs/CLAUDE-SALES-AUTOPILOT.md) reads and writes
 * those files every run. The only thing the backend ever does to them is record
 * a payment, so the next autopilot run knows to stop selling and start
 * onboarding. Same compare-and-swap commit as promote.js.
 */

import { updateJson } from './github.js';

/**
 * @returns {Promise<{ marked: boolean, reason: string, source?: string }>} never throws for an
 * expected condition (no lead file = an inbound/demo-form buyer, not outreach).
 */
export async function markLeadPaid(leadId, info = {}) {
  if (!leadId) return { marked: false, reason: 'no lead id' };
  if (!/^[a-z0-9][a-z0-9-]{1,79}$/.test(leadId)) return { marked: false, reason: 'bad lead id' };
  if (!process.env.GITHUB_TOKEN) return { marked: false, reason: 'GITHUB_TOKEN is not set on the backend' };

  let missing = false;
  let already = false;
  let source = '';
  const res = await updateJson(`crm/leads/${leadId}.json`, (cur) => {
    if (!cur) { missing = true; return null; }
    source = cur.source || '';
    if (cur.status === 'paid' || cur.status === 'live') { already = true; return null; }
    const now = new Date().toISOString();
    const next = {
      ...cur,
      status: 'paid',
      paid: {
        at: now,
        tier: info.tier || '',
        amount: info.amount ?? null,
        email: info.email || '',
        name: info.name || '',
        phone: info.phone || '',
        customer_id: info.customer_id || '',
        subscription_id: info.subscription_id || '',
      },
      history: [...(cur.history || []), { at: now, by: 'stripe-webhook', note: `paid ${info.tier || ''} $${info.amount ?? ''}` }],
    };
    return { data: next, message: `Lead ${leadId} paid (${info.tier || '?'}) [autopilot]` };
  }, (d) => JSON.stringify(d, null, 2) + '\n');

  if (missing) return { marked: false, reason: 'not an outreach lead' };
  if (already) return { marked: true, reason: 'already marked', source };
  return { marked: !!res.written, reason: res.written ? 'committed' : 'nothing written', source };
}
