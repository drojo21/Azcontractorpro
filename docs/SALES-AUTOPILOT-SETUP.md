# $25 website + Claude sales autopilot — setup (about 20 minutes)

What runs by itself once this is done:

```
06:05  prospect.yml       ROC new licensees + Google Maps no-website businesses → crm/leads/
3×/day Claude scheduled   find public emails → build free site (ROC builder or Claude-written page)
       task               → email it (drafts for your OK until 20 approved, then sends itself)
                          → answer replies, make requested edits, send checkout link, follow up day 3 + 7
any    Stripe Checkout    $25 first month + $25 last month → webhook marks the lead paid
       stripe-webhook     cancel → prepaid last month used automatically ($0 final invoice)
next   Claude run         onboarding email (domain, photos, hours) → live → 30 days later: marketing pitch
```

## 1. Stripe — create the $25 prices (2 min)

```bash
cd backend && npm ci
STRIPE_SECRET_KEY=sk_test_... node stripe-setup.mjs   # test mode first
STRIPE_SECRET_KEY=sk_live_... node stripe-setup.mjs   # then live
```

Adds `acp_basic_monthly` ($25/mo) and `acp_basic_setup` ($25 one-time = prepaid last month).
Existing tiers are untouched.

Stripe Dashboard → Settings → Billing → **Customer portal** → Cancellations: **"Cancel at end of
billing period"**. (Immediate cancels can't use the prepaid month; you'd get a "refund $25 by
hand" email instead.)

## 2. Merge the pull request into Main1

Netlify redeploys the backend; demo sites rebuild with the $25 "Keep my website" offer.

## 3. Apps Script (3 min)

Paste the repo versions of **demo.gs** and **stripe.gs** into the router project, then
Deploy → Manage deployments → ✏️ → **New version** (never "New deployment").

## 4. GitHub → Settings → Secrets → Actions (optional, for Google Maps leads)

`GOOGLE_PLACES_KEY` — a Google Cloud API key with **Places API (New)** enabled, restricted to
that API. Without it, prospecting runs on ROC leads only. Read Google's Maps Platform terms
first: they limit storing Places data, which is why `maps_leads.py` purges unconverted Maps
leads after 30 days.

## 5. Refresh the ROC active list

The snapshot in `data/roc-active.csv.gz` is from 2026-09-08. Contractors licensed after that
fail the licence gate and land on the call list instead of getting a demo. Refresh it
(see docs/AUTOPILOT.md, "What stays human") and update `data/buildable-tucson.csv` with new
licensees, at least monthly.

## 6. Gmail connection

The Gmail connector in Claude must be signed in as **azcontractorpro@gmail.com** (the sending
account in `crm/settings.json`). If it's another account, the autopilot builds sites but sends
and drafts nothing, and says so in its summary.

## 7. Day to day

- **Gmail → Drafts:** Claude's emails wait there. Edit if you want, hit Send. Delete = "don't
  email this one". After 20 sent, `crm/settings.json` flips to `"mode": "auto"` by itself.
- **Gmail label AZCP/Needs-Daniel:** people who want marketing, a call, a refund, or anything
  unusual. Each lead file has `needs_daniel` with one line. Clear it when done:
  `python3 scripts/crm.py set <id> needs_daniel=`
- **crm/call-list.csv:** leads with a phone but no public email. Call them; if they want a
  site, add their email: `crm.py set <id> email=… status=ready` and Claude takes it from there.
- **Stop everything:** set `"paused": true` in `crm/settings.json`.
- **Back to approving every email:** set `"mode": "approve"` and `"auto_switch": false`.

## Limits worth knowing

- Gmail personal accounts get throttled or flagged when they send lots of cold email. The cap is
  12 new outreach emails a day (`daily_new_outreach_cap`). Raise it slowly, or move sending to
  a Google Workspace mailbox on azcontractorpro.net with SPF/DKIM/DMARC before scaling.
- ROC data has phone numbers but no emails, so many contractor leads end up on the call list.
  Inbound demo requests and ads still bring emails in directly.
- Claude replies on its run schedule (about 10:40am, 1:40pm and 4:40pm Arizona, Mon–Sat), not instantly.
