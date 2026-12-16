#!/usr/bin/env python3
"""
publish_custom.py — publish a hand-built (Claude-written) site from sites/<id>/
for a non-contractor outreach lead, through the same backend /api/deploy.

    BUILDER_KEY=... python3 scripts/publish_custom.py                # sites changed in the last commit
    BUILDER_KEY=... python3 scripts/publish_custom.py --only some-id
    python3 scripts/publish_custom.py --dry-run --only some-id

Contractor (ROC) sites do NOT come through here — they go clients/ → build_site.py
→ publish.py, which enforces the licence gate. These pages make no licensure
claim, so they are sent as plain files (no `client` record → no ROC gate).

After a deploy the URL and Netlify site id are written into crm/leads/<id>.json
(site.url, site.netlify_site_id) and the lead moves site_building → site_live.
The workflow commits that back.
"""
import argparse, json, os, re, subprocess, sys, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import crm  # noqa: E402

MAX_BYTES = 5_000_000
FORBIDDEN = [
    (re.compile(r"\bROC\s*#?\s*\d", re.I), "mentions a ROC licence number — custom sites must not claim licensure"),
    (re.compile(r"licensed,?\s+bonded", re.I), "claims 'licensed, bonded' — not verifiable for a custom site"),
    (re.compile(r"<script[^>]+src=[\"']https?://(?!cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com)", re.I), "loads a script from an unknown host"),
]


def changed_ids():
    try:
        out = subprocess.check_output(["git", "diff", "--name-only", "HEAD~1", "HEAD"], cwd=ROOT, text=True)
    except subprocess.CalledProcessError:
        return []
    return sorted({p.split("/")[1] for p in out.splitlines() if p.startswith("sites/") and p.count("/") >= 2 and not p.split("/")[1].startswith("_")})


def check(site_dir: Path, lead: dict) -> list:
    problems = []
    index = site_dir / "index.html"
    if not index.exists():
        return ["index.html is missing"]
    html = index.read_text()
    for rx, why in FORBIDDEN:
        if rx.search(html):
            problems.append(why)
    unpaid = lead.get("status") not in ("paid", "live")
    if unpaid and 'name="robots" content="noindex' not in html:
        problems.append('an unpaid demo must carry <meta name="robots" content="noindex">')
    if unpaid and "/api/checkout?tier=basic&" not in html.replace("&amp;", "&"):
        problems.append("an unpaid demo must carry its $25 checkout button (crm.py checkout-url <id>)")
    return problems


def files_of(folder: Path) -> dict:
    out, total = {}, 0
    for f in folder.rglob("*"):
        if f.is_file() and not f.name.startswith("."):
            text = f.read_text()
            total += len(text.encode())
            out[str(f.relative_to(folder)).replace(os.sep, "/")] = text
    if total > MAX_BYTES:
        sys.exit(f"{folder.name}: {total} bytes is too big for a one-page site")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    cfg = json.loads((ROOT / "config" / "acp.json").read_text())
    backend = os.environ.get("BACKEND_URL") or cfg["backend_url"]
    key = os.environ.get("BUILDER_KEY", "")
    ids = a.only or changed_ids()
    if not ids:
        print("no custom sites changed"); return
    bad = 0
    for sid in ids:
        folder = ROOT / "sites" / sid
        if not folder.is_dir():
            print(f"  skip {sid}: no sites/{sid}/"); continue
        lead = crm.load(sid)
        problems = check(folder, lead)
        if problems:
            print(f"  REFUSE {sid}: " + "; ".join(problems)); bad += 1; continue
        payload = {"files": files_of(folder), "clientId": sid, "businessName": lead["business_name"], "tier": "custom"}
        pinned = (lead.get("site") or {}).get("netlify_site_id")
        if pinned:
            payload["siteId"] = pinned
        if a.dry_run:
            print(f"  would publish {sid}: {len(payload['files'])} file(s), site={pinned or 'NEW'}"); continue
        req = urllib.request.Request(f"{backend.rstrip('/')}/api/deploy", data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "x-builder-key": key})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                res = json.loads(r.read())
        except urllib.error.HTTPError as e:
            print(f"  FAIL {sid} [{e.code}]: {e.read()[:300]!r}"); bad += 1; continue
        site = lead.setdefault("site", {})
        site.update({"kind": "custom", "netlify_site_id": res.get("siteId", pinned or ""),
                     "url": res.get("defaultUrl") or res.get("url", ""), "claim_url": res.get("claimUrl") or ""})
        if lead.get("status") == "site_building":
            lead["status"] = "site_live"
        site["built_at"] = crm.iso(crm.now())
        crm.history(lead, f"published {site['url']}", "publish_custom.py")
        crm.save(lead)
        print(f"  ok   {sid} -> {site['url']}")
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
