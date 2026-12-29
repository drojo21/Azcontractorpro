# AZ Contractor Pro — notes for Claude

- Default branch is **Main1** (not `main`). Pushing to Main1 triggers builds.
- Scheduled "sales autopilot" runs: follow `docs/CLAUDE-SALES-AUTOPILOT.md` exactly.
- Outbound CRM: `crm/` (one JSON per lead), always changed through `scripts/crm.py`.
- Contractor sites: `clients/<id>/client.json` → `builder/` → `deploy.yml`. Never bypass the ROC licence gate.
- Non-contractor sites: `sites/<id>/index.html` → `custom-sites.yml`. Template in `sites/_template/`.
- Phone-first lane: call-list leads get demos too (`crm.py call-site`); Daniel works them at
  `/admin/calls.html` (backend `calls.js` → `crm/calls/*.json` → `crm.py apply-calls`).
- Tests: `cd backend && node --experimental-test-module-mocks test-stripe.mjs` (also `test-basic-tier.mjs`,
  `test-autopilot.mjs`, `test-calls.mjs`), `node apps-script/test/run-tests.mjs`, `python3 core/test_parity.py`.
- Secrets never go in the repo. They live in GitHub Actions secrets and Netlify env vars.
