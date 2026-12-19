#!/usr/bin/env python3
"""
crm.py — the outbound sales CRM. One JSON file per lead in crm/leads/.

The Claude sales autopilot (docs/CLAUDE-SALES-AUTOPILOT.md) drives everything
through this script so the bookkeeping is deterministic: Claude decides what to
say; this decides what is due, what is allowed, and what gets recorded.

    python3 scripts/crm.py due                    # what this run should do, as JSON
    python3 scripts/crm.py show <id>
    python3 scripts/crm.py set <id> status=site_building email=a@b.com
    python3 scripts/crm.py log <id> "replied: asked about domains"
    python3 scripts/crm.py touch <id> outreach --thread <gmail thread id> [--draft <draft id>]
    python3 scripts/crm.py sent <id>              # a draft Daniel approved was sent
    python3 scripts/crm.py checkout-url <id>
    python3 scripts/crm.py optout <email>         # unsubscribe → never emailed again
    python3 scripts/crm.py can-email <email>      # exit 0 = allowed
    python3 scripts/crm.py import-roc [--csv data/buildable-tucson.csv] [--limit 10]
    python3 scripts/crm.py add --json '{"source":"maps", ...}'
    python3 scripts/crm.py roc-site <id> <client_id>  # a ROC demo was generated for this lead
    python3 scripts/crm.py sync-sites             # site_building → site_live once deployed
    python3 scripts/crm.py call-list              # writes crm/call-list.csv
    python3 scripts/crm.py call-site <id> <client_id> # demo built for a call-list lead (stays call_list)
    python3 scripts/crm.py call-result <id> <outcome> [--email a@b.com] [--note "..."]
    python3 scripts/crm.py call-sheet             # writes crm/call-sheet.json for the phone call page
    python3 scripts/crm.py apply-calls            # applies crm/calls/*.json logged from the call page
    python3 scripts/crm.py stats
    python3 scripts/crm.py validate

Lead status flow:
    new ─► (find email) ─► ready ─► site_building ─► site_live ─► contacted ─► replied ─► paid ─► live
              └─ no email ─► call_list                     (follow-ups)  └─► dead / unsubscribed
Flags: needs_daniel = "<reason>" (Claude stops and leaves it for Daniel).

Phone-first lane (most new ROC licensees publish no email):
    call_list ─► demo built anyway (call-site) ─► Daniel calls/texts from the call page
        ├─ got_email      ─► site_live (or ready) → the normal email flow takes over
        ├─ interested     ─► stays call_list, flagged hot; Daniel texts the checkout link
        └─ not_interested / wrong_number ─► dead
"""
import argparse, csv, json, re, sys, unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CRM = ROOT / "crm"
LEADS = CRM / "leads"
SETTINGS = CRM / "settings.json"
SUPPRESS = CRM / "suppression.txt"
CFG = ROOT / "config" / "acp.json"

CALLS = CRM / "calls"
CALL_SHEET = CRM / "call-sheet.json"
CALL_OUTCOMES = {
    # outcome: (counts as an attempt, reached a person)
    "no_answer": (True, False), "voicemail": (True, False), "texted": (True, False),
    "call_back": (True, True), "interested": (True, True), "got_email": (True, True),
    "not_interested": (True, True), "wrong_number": (True, False),
}
STATUSES = ["new","call_list", "ready", "site_building", "site_live", "contacted", "replied",
            "paid", "live", "dead", "unsubscribed"]
TERMINAL = {"dead", "unsubscribed"}
SOURCES = {"roc", "maps", "inbound"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,79}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def parse(s):
    try:
        return datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")[:70] or "lead"


def settings() -> dict:
    return json.loads(SETTINGS.read_text())


def save_settings(s: dict):
    SETTINGS.write_text(json.dumps(s, indent=2) + "\n")


def path(lead_id: str) -> Path:
    if not ID_RE.match(lead_id or ""):
        sys.exit(f"bad lead id: {lead_id!r}")
    return LEADS / f"{lead_id}.json"


def load(lead_id: str) -> dict:
    p = path(lead_id)
    if not p.exists():
        sys.exit(f"no such lead: {lead_id}")
    return json.loads(p.read_text())


def save(lead: dict):
    lead["updated_at"] = iso(now())
    path(lead["id"]).write_text(json.dumps(lead, indent=2, ensure_ascii=False) + "\n")


def all_leads():
    for p in sorted(LEADS.glob("*.json")):
        try:
            yield json.loads(p.read_text())
        except json.JSONDecodeError:
            print(f"WARN unreadable {p.name}", file=sys.stderr)


def suppressed() -> set:
    if not SUPPRESS.exists():
        return set()
    return {l.strip().lower() for l in SUPPRESS.read_text().splitlines() if l.strip() and not l.startswith("#")}


def history(lead: dict, note: str, by: str = "claude"):
    lead.setdefault("history", []).append({"at": iso(now()), "by": by, "note": note})


def new_lead(**kw) -> dict:
    base = {
        "id": "", "source": "", "business_name": "", "category": "", "city": "", "state": "AZ",
        "phone": "", "email": "", "email_source": "", "owner_first_name": "",
        "roc_number": "", "license_class": "", "maps": {},
        "status": "new", "needs_daniel": "",
        "site": {"kind": "", "url": "", "built_at": ""},
        "touches": [], "thread_id": "", "pending_draft_id": "",
        "paid": {}, "live_at": "", "marketing_pitched_at": "",
        "created_at": iso(now()), "updated_at": iso(now()), "history": [],
    }
    base.update({k: v for k, v in kw.items() if v is not None})
    return base


def checkout_url(lead: dict, tier: str = "basic") -> str:
    cfg = json.loads(CFG.read_text())
    return f"{cfg['backend_url'].rstrip('/')}/api/checkout?tier={tier}&client={lead['id']}"


# ------------------------------------------------------------------ due

def due(s: dict) -> dict:
    """Everything this run should act on, oldest first, with caps applied."""
    t = now()
    gaps = s.get("follow_up_days", [3, 7])
    cap = int(s.get("daily_new_outreach_cap", 12))
    today = t.date().isoformat()
    sent_today = sum(1 for l in all_leads() for x in l.get("touches", [])
                     if x.get("kind") == "outreach" and str(x.get("at", "")).startswith(today))
    out = {k: [] for k in ("find_email", "build_site", "build_call_site", "check_site", "first_email",
                           "follow_up", "awaiting_approval", "onboard", "marketing_pitch", "needs_daniel")}
    blocked = suppressed()
    for l in all_leads():
        st = l.get("status")
        if l.get("needs_daniel"):
            out["needs_daniel"].append({"id": l["id"], "reason": l["needs_daniel"]})
            continue
        if st in TERMINAL:
            continue
        if l.get("email", "").lower() in blocked and st not in ("paid", "live"):
            continue
        if l.get("pending_draft_id"):
            out["awaiting_approval"].append({"id": l["id"], "draft_id": l["pending_draft_id"]})
            continue
        if st == "call_list":
            # No public email: build the demo anyway so Daniel has something to show on the call.
            if l.get("source") == "roc" and l.get("phone") and not (l.get("site") or {}).get("client_id"):
                out["build_call_site"].append((l.get("created_at", ""), l["id"]))
        elif st == "new":
            out["find_email"].append(l["id"])
        elif st == "ready":
            out["build_site"].append(l["id"])
        elif st == "site_building":
            out["check_site"].append(l["id"])
        elif st == "site_live" and not l.get("touches"):
            out["first_email"].append(l["id"])
        elif st == "contacted":
            n = sum(1 for x in l.get("touches", []) if x.get("kind") in ("outreach", "follow_up"))
            lt = (l.get("touches") or [{}])[-1]
            last = parse(lt.get("sent_at") or lt.get("at"))
            if n - 1 < len(gaps):
                if last and t - last >= timedelta(days=gaps[n - 1]):
                    out["follow_up"].append({"id": l["id"], "number": n})
            elif last and t - last >= timedelta(days=gaps[-1]):
                out.setdefault("give_up", []).append(l["id"])
        elif st == "paid" and not l.get("onboarded_at"):
            out["onboard"].append(l["id"])
        elif st == "live" and not l.get("marketing_pitched_at"):
            live = parse(l.get("live_at"))
            if live and t - live >= timedelta(days=int(s.get("marketing_pitch_after_days", 30))):
                out["marketing_pitch"].append(l["id"])
    room = max(0, cap - sent_today)
    out["first_email"] = out["first_email"][:room]
    # Don't build more sites than we can email in the next couple of days.
    out["build_site"] = out["build_site"][:max(0, cap * 2 - len(out["check_site"]))]
    # Newest licences first: they're the likeliest to still need a website.
    out["build_call_site"] = [i for _, i in sorted(out["build_call_site"], reverse=True)][:int(s.get("call_sites_per_run", 10))]
    out["meta"] = {
        "mode": s.get("mode", "approve"),
        "approved_sends": s.get("approved_sends", 0),
        "approve_until": s.get("approve_until", 20),
        "outreach_sent_today": sent_today, "outreach_room_today": room,
        "send_emails": s.get("mode") == "auto",
    }
    return out


# ------------------------------------------------------------- commands

def cmd_set(a):
    lead = load(a.id)
    for kv in a.pairs:
        k, _, v = kv.partition("=")
        if k == "status" and v not in STATUSES:
            sys.exit(f"status must be one of {STATUSES}")
        if k == "email" and v and not EMAIL_RE.match(v):
            sys.exit(f"not an email: {v}")
        if "." in k:  # site.url=...
            a1, a2 = k.split(".", 1)
            lead.setdefault(a1, {})[a2] = v
        else:
            lead[k] = v
    if any(kv.startswith("status=live") for kv in a.pairs) and not lead.get("live_at"):
        lead["live_at"] = iso(now())
    history(lead, "set " + ", ".join(a.pairs), a.by)
    save(lead)
    print(json.dumps({k: lead.get(k) for k in ("id", "status", "email", "needs_daniel")}))


def cmd_touch(a):
    lead = load(a.id)
    if lead.get("email", "").lower() in suppressed():
        sys.exit("REFUSED: this address opted out")
    entry = {"at": iso(now()), "kind": a.kind}
    if a.thread:
        lead["thread_id"] = a.thread
        entry["thread"] = a.thread
    if a.draft:
        # approval mode: drafted, not sent. `sent` finishes it once Daniel sends.
        lead["pending_draft_id"] = a.draft
        entry["draft"] = a.draft
        entry["pending"] = True
        history(lead, f"drafted {a.kind} (draft {a.draft}) for approval", a.by)
    else:
        history(lead, f"sent {a.kind}", a.by)
    lead.setdefault("touches", []).append(entry)
    if a.kind in ("outreach", "follow_up") and lead["status"] in ("site_live", "contacted"):
        lead["status"] = "contacted"
    save(lead)
    print("ok")


def cmd_sent(a):
    """Daniel approved (sent) the pending draft. Counts toward switching to auto."""
    lead = load(a.id)
    for t in reversed(lead.get("touches", [])):
        if t.get("pending"):
            t.pop("pending")
            t["sent_at"] = iso(now())
            if a.thread:
                t["thread"] = a.thread
                lead["thread_id"] = a.thread
            break
    lead["pending_draft_id"] = ""
    history(lead, "draft approved and sent by Daniel", a.by)
    save(lead)
    s = settings()
    s["approved_sends"] = int(s.get("approved_sends", 0)) + 1
    flipped = False
    if s.get("mode") == "approve" and s["approved_sends"] >= int(s.get("approve_until", 20)) and s.get("auto_switch", True):
        s["mode"] = "auto"
        s["switched_to_auto_at"] = iso(now())
        flipped = True
    save_settings(s)
    print(json.dumps({"approved_sends": s["approved_sends"], "mode": s["mode"], "switched_to_auto_now": flipped}))


def cmd_discarded(a):
    """Daniel deleted the draft instead of sending it → treat as a 'no' on that lead."""
    lead = load(a.id)
    lead["touches"] = [t for t in lead.get("touches", []) if not t.get("pending")]
    lead["pending_draft_id"] = ""
    lead["needs_daniel"] = "you deleted the draft — tell Claude why in a note, or set status=dead"
    history(lead, "draft deleted by Daniel without sending", a.by)
    save(lead)
    print("ok")


def cmd_roc_site(a):
    """A ROC demo was generated as clients/<client_id>/. The lead takes that id, so
    the Stripe purchase (client=<client_id>) and this lead are the same record."""
    lead = load(a.id)
    if not ID_RE.match(a.client_id):
        sys.exit("bad client id")
    lead["site"] = {**(lead.get("site") or {}), "kind": "roc", "client_id": a.client_id}
    lead["status"] = "site_building"
    if a.client_id != lead["id"]:
        if path(a.client_id).exists():
            sys.exit(f"another lead already uses {a.client_id}")
        path(lead["id"]).unlink()
        history(lead, f"renamed from {lead['id']} to match its site", a.by)
        lead["id"] = a.client_id
    history(lead, f"demo site requested: clients/{a.client_id}/", a.by)
    save(lead)
    print(lead["id"])


def site_url_for(client_id: str) -> str:
    cj = ROOT / "clients" / client_id / "client.json"
    if not cj.exists():
        return ""
    d = (json.loads(cj.read_text()).get("deploy") or {})
    return d.get("netlify_subdomain") and f"https://{d['netlify_subdomain']}" or d.get("netlify_url", "")


def rename_lead(lead: dict, new_id: str, by: str):
    if new_id != lead["id"]:
        if path(new_id).exists():
            sys.exit(f"another lead already uses {new_id}")
        path(lead["id"]).unlink()
        history(lead, f"renamed from {lead['id']} to match its site", by)
        lead["id"] = new_id


def cmd_call_site(a):
    """A demo was generated for a call-list lead. Same as roc-site, but the lead stays
    on the call list: there is no email to send it to, Daniel calls or texts instead."""
    lead = load(a.id)
    if lead.get("status") != "call_list":
        sys.exit(f"{a.id} is {lead.get('status')}, not call_list — use roc-site")
    if not ID_RE.match(a.client_id):
        sys.exit("bad client id")
    lead["site"] = {**(lead.get("site") or {}), "kind": "roc", "client_id": a.client_id}
    rename_lead(lead, a.client_id, a.by)
    history(lead, f"call-list demo requested: clients/{a.client_id}/", a.by)
    save(lead)
    print(lead["id"])


def cmd_call_result(a):
    """Record how a call/text went. Moves the lead only when the outcome decides it."""
    if a.outcome not in CALL_OUTCOMES:
        sys.exit(f"outcome must be one of {sorted(CALL_OUTCOMES)}")
    lead = load(a.id)
    if lead.get("status") in TERMINAL | {"paid", "live"}:
        print(f"skip: {lead['id']} is {lead['status']}")
        return
    attempt, reached = CALL_OUTCOMES[a.outcome]
    c = lead.setdefault("call", {"attempts": 0, "reached": False, "last_outcome": "", "last_at": "", "notes": []})
    c["attempts"] = int(c.get("attempts", 0)) + (1 if attempt else 0)
    c["reached"] = bool(c.get("reached")) or reached
    c["last_outcome"] = a.outcome
    c["last_at"] = a.at or iso(now())
    if a.note:
        c.setdefault("notes", []).append({"at": c["last_at"], "note": a.note[:500]})
    if a.outcome == "interested":
        c["hot"] = True
    note = f"call: {a.outcome}" + (f" — {a.note[:200]}" if a.note else "")
    if a.outcome == "got_email":
        email = (a.email or "").strip()
        if not EMAIL_RE.match(email):
            sys.exit("got_email needs --email with a valid address")
        lead["email"] = email
        lead["email_source"] = "told Daniel on the phone"
        # Demo already up → the first email goes out next run; otherwise build it first.
        lead["status"] = "site_live" if (lead.get("site") or {}).get("url") else "ready"
        note += f" → {lead['status']}"
    elif a.outcome in ("not_interested", "wrong_number"):
        lead["status"] = "dead"
        note += " → dead"
    history(lead, note, a.by)
    save(lead)
    print(json.dumps({"id": lead["id"], "status": lead["status"], "call": c}))


def cmd_call_sheet(a):
    """crm/call-sheet.json — what the phone call page (backend /admin/calls.html) shows."""
    s = settings()
    cfg = json.loads(CFG.read_text())
    rows = []
    for l in all_leads():
        if l.get("status") != "call_list" or not l.get("phone"):
            continue
        c = l.get("call") or {}
        rows.append({
            "id": l["id"], "business": l.get("business_name", ""), "first_name": (l.get("owner_first_name") or "").title(),
            "trade": l.get("category", ""), "city": (l.get("city") or "").title(), "phone": l["phone"],
            "roc": l.get("roc_number", ""), "license_class": l.get("license_class", ""),
            "demo_url": (l.get("site") or {}).get("url", ""), "checkout_url": checkout_url(l),
            "attempts": int(c.get("attempts", 0)), "hot": bool(c.get("hot")),
            "last_outcome": c.get("last_outcome", ""), "last_at": c.get("last_at", ""),
            "notes": [n.get("note", "") for n in (c.get("notes") or [])][-3:],
            "added": l.get("created_at", "")[:10],
        })
    # Hot first, then ones with a demo to show, then fewest tries, then newest licence.
    rows.sort(key=lambda r: r["added"], reverse=True)
    rows.sort(key=lambda r: (not r["hot"], not r["demo_url"], r["attempts"]))
    out = {"generated_at": iso(now()), "from_name": s.get("from_name", "Daniel Rojo"),
           "business_name": s.get("business_name", "AZ Contractor Pro"), "phone": s.get("phone", ""),
           "sales_site": cfg.get("sales_site_url", ""), "leads": rows}
    CALL_SHEET.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
    print(f"{len(rows)} on the call sheet ({sum(1 for r in rows if r['demo_url'])} with a demo) → {CALL_SHEET.relative_to(ROOT)}")


def cmd_apply_calls(a):
    """Apply crm/calls/*.json (one per tap on the call page, committed by backend calls.js), then delete them."""
    if not CALLS.exists():
        print("0 call results"); return
    done = 0
    for p in sorted(CALLS.glob("*.json")):
        try:
            ev = json.loads(p.read_text())
        except json.JSONDecodeError:
            print(f"WARN unreadable {p.name}", file=sys.stderr); continue
        lid = ev.get("lead_id", "")
        if not ID_RE.match(lid) or not path(lid).exists() or ev.get("outcome") not in CALL_OUTCOMES:
            print(f"WARN skipping {p.name}: unknown lead or outcome", file=sys.stderr)
            p.unlink(); continue
        ns = argparse.Namespace(id=lid, outcome=ev["outcome"], email=ev.get("email", ""),
                                note=ev.get("note", ""), at=ev.get("at", ""), by="call page")
        try:
            cmd_call_result(ns)
        except SystemExit as e:
            print(f"WARN {p.name}: {e}", file=sys.stderr)
        p.unlink()
        done += 1
    print(f"{done} call result(s) applied")


def cmd_sync_sites(a):
    """site_building → site_live once the deploy run has recorded a URL."""
    n = 0
    for lead in all_leads():
        site = lead.get("site") or {}
        if lead.get("status") == "call_list" and site.get("client_id") and not site.get("url"):
            url = site_url_for(site.get("client_id"))
            if url:
                lead["site"]["url"] = url
                lead["site"]["built_at"] = iso(now())
                history(lead, f"call-list demo live: {url}", "crm.py")
                save(lead)
                n += 1
            continue
        if lead.get("status") != "site_building":
            continue
        url = ""
        if site.get("kind") == "roc":
            url = site_url_for(site.get("client_id") or lead["id"])
        else:
            url = site.get("url", "")
        if url:
            lead["site"]["url"] = url
            lead["site"]["built_at"] = lead["site"].get("built_at") or iso(now())
            lead["status"] = "site_live"
            history(lead, f"site live: {url}", "crm.py")
            save(lead)
            n += 1
    print(f"{n} site(s) went live")


def cmd_optout(a):
    email = a.email.strip().lower()
    have = suppressed()
    if email not in have:
        SUPPRESS.parent.mkdir(parents=True, exist_ok=True)
        with SUPPRESS.open("a") as fh:
            fh.write(email + "\n")
    for l in all_leads():
        if l.get("email", "").lower() == email and l.get("status") not in ("paid", "live"):
            l["status"] = "unsubscribed"
            history(l, "opted out", a.by)
            save(l)
    print("ok")


def cmd_can_email(a):
    e = a.email.strip().lower()
    if not EMAIL_RE.match(e):
        print("no: not an email"); sys.exit(1)
    if e in suppressed():
        print("no: opted out"); sys.exit(1)
    print("yes")


def cmd_import_roc(a):
    existing = {p.stem for p in LEADS.glob("*.json")}
    real_clients = set()
    for cj in (ROOT / "clients").glob("*/client.json"):
        try:
            c = json.loads(cj.read_text())
        except json.JSONDecodeError:
            continue
        if not (c.get("deploy") or {}).get("demo"):
            real_clients.add(re.sub(r"\D", "", str(c.get("roc_number", ""))))
    added = 0
    with open(ROOT / a.csv, newline="") as fh:
        for r in csv.DictReader(fh):
            if added >= a.limit:
                break
            lid = slug(r.get("client_id") or r["business_name"])
            roc = re.sub(r"\D", "", r.get("roc_number", ""))
            if lid in existing or roc in real_clients or r.get("website"):
                continue
            lead = new_lead(id=lid, source="roc", business_name=r["business_name"],
                            category=r.get("trade", ""), city=r.get("city", ""), phone=r.get("phone", ""),
                            email=r.get("email", ""), owner_first_name=r.get("owner_first_name", ""),
                            roc_number=roc, license_class=r.get("license_class", ""))
            if lead["email"]:
                lead["status"] = "ready"
                lead["email_source"] = "ROC data"
            history(lead, f"imported from {a.csv}", "crm.py")
            save(lead)
            existing.add(lid)
            added += 1
    print(f"imported {added}")


def cmd_add(a):
    d = json.loads(a.json)
    if d.get("source") not in SOURCES:
        sys.exit(f"source must be one of {sorted(SOURCES)}")
    if not d.get("business_name"):
        sys.exit("business_name required")
    lid = d.get("id") or slug(d["business_name"] + "-" + d.get("city", ""))
    if path(lid).exists():
        print(f"exists {lid}"); return
    lead = new_lead(**{**d, "id": lid})
    if lead.get("email") and lead["status"] == "new":
        lead["status"] = "ready"
    history(lead, f"added ({d['source']})", a.by)
    save(lead)
    print(lid)


def cmd_call_list(a):
    rows = [l for l in all_leads() if l.get("status") == "call_list" and l.get("phone")]
    out = CRM / "call-list.csv"
    with out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "business_name", "owner_first_name", "category", "city", "phone", "source", "added"])
        for l in rows:
            w.writerow([l["id"], l["business_name"], l.get("owner_first_name", ""), l.get("category", ""),
                        l.get("city", ""), l["phone"], l["source"], l["created_at"][:10]])
    print(f"{len(rows)} on the call list → {out.relative_to(ROOT)}")


def cmd_stats(a):
    from collections import Counter
    leads = list(all_leads())
    c = Counter(l.get("status") for l in leads)
    s = settings()
    paid = [l for l in leads if l.get("status") in ("paid", "live")]
    print(json.dumps({
        "leads": len(leads), "by_status": dict(c),
        "customers": len(paid), "mrr_basic_usd": 25 * sum(1 for l in paid if (l.get("paid") or {}).get("tier") == "basic"),
        "needs_daniel": [l["id"] for l in leads if l.get("needs_daniel")],
        "mode": s.get("mode"), "approved_sends": s.get("approved_sends", 0),
    }, indent=2))


def cmd_validate(a):
    bad = 0
    for l in all_leads():
        errs = []
        if not ID_RE.match(l.get("id", "")): errs.append("id")
        if l.get("status") not in STATUSES: errs.append(f"status {l.get('status')}")
        if l.get("source") not in SOURCES: errs.append(f"source {l.get('source')}")
        if l.get("email") and not EMAIL_RE.match(l["email"]): errs.append("email")
        if l.get("status") in ("contacted", "replied") and not l.get("email"): errs.append("contacted without email")
        if errs:
            bad += 1
            print(f"  {l.get('id')}: {', '.join(errs)}")
    s = settings()
    if s.get("mode") not in ("approve", "auto"): print("  settings.mode must be approve|auto"); bad += 1
    if not s.get("mailing_address"): print("  settings.mailing_address is required (CAN-SPAM)"); bad += 1
    print("ok" if not bad else f"{bad} problem(s)")
    sys.exit(1 if bad else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--by", default="claude")
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("due")
    p = sp.add_parser("show"); p.add_argument("id")
    p = sp.add_parser("set"); p.add_argument("id"); p.add_argument("pairs", nargs="+")
    p = sp.add_parser("log"); p.add_argument("id"); p.add_argument("note")
    p = sp.add_parser("touch"); p.add_argument("id"); p.add_argument("kind",
        choices=["outreach", "follow_up", "reply", "onboarding", "marketing_pitch", "other"])
    p.add_argument("--thread"); p.add_argument("--draft")
    p = sp.add_parser("sent"); p.add_argument("id"); p.add_argument("--thread")
    p = sp.add_parser("discarded"); p.add_argument("id")
    p = sp.add_parser("checkout-url"); p.add_argument("id"); p.add_argument("--tier", default="basic")
    p = sp.add_parser("optout"); p.add_argument("email")
    p = sp.add_parser("roc-site"); p.add_argument("id"); p.add_argument("client_id")
    sp.add_parser("sync-sites")
    p = sp.add_parser("can-email"); p.add_argument("email")
    p = sp.add_parser("import-roc"); p.add_argument("--csv", default="data/buildable-tucson.csv"); p.add_argument("--limit", type=int, default=10)
    p = sp.add_parser("add"); p.add_argument("--json", required=True)
    sp.add_parser("call-list"); sp.add_parser("stats"); sp.add_parser("validate")
    p = sp.add_parser("call-site"); p.add_argument("id"); p.add_argument("client_id")
    p = sp.add_parser("call-result"); p.add_argument("id"); p.add_argument("outcome")
    p.add_argument("--email", default=""); p.add_argument("--note", default=""); p.add_argument("--at", default="")
    sp.add_parser("call-sheet"); sp.add_parser("apply-calls")
    a = ap.parse_args()
    LEADS.mkdir(parents=True, exist_ok=True)

    if a.cmd == "due": print(json.dumps(due(settings()), indent=2))
    elif a.cmd == "show": print(json.dumps(load(a.id), indent=2, ensure_ascii=False))
    elif a.cmd == "set": cmd_set(a)
    elif a.cmd == "log":
        l = load(a.id); history(l, a.note, a.by); save(l); print("ok")
    elif a.cmd == "touch": cmd_touch(a)
    elif a.cmd == "sent": cmd_sent(a)
    elif a.cmd == "discarded": cmd_discarded(a)
    elif a.cmd == "checkout-url": print(checkout_url(load(a.id), a.tier))
    elif a.cmd == "optout": cmd_optout(a)
    elif a.cmd == "roc-site": cmd_roc_site(a)
    elif a.cmd == "sync-sites": cmd_sync_sites(a)
    elif a.cmd == "can-email": cmd_can_email(a)
    elif a.cmd == "import-roc": cmd_import_roc(a)
    elif a.cmd == "add": cmd_add(a)
    elif a.cmd == "call-list": cmd_call_list(a)
    elif a.cmd == "stats": cmd_stats(a)
    elif a.cmd == "validate": cmd_validate(a)
    elif a.cmd == "call-site": cmd_call_site(a)
    elif a.cmd == "call-result": cmd_call_result(a)
    elif a.cmd == "call-sheet": cmd_call_sheet(a)
    elif a.cmd == "apply-calls": cmd_apply_calls(a)


if __name__ == "__main__":
    main()
