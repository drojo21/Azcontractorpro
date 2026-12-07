#!/usr/bin/env python3
"""
maps_leads.py — find Tucson businesses on Google Maps that have NO website,
and add them to the CRM as source=maps leads.

    GOOGLE_PLACES_KEY=... python3 scripts/maps_leads.py            # uses crm/settings.json maps_queries
    GOOGLE_PLACES_KEY=... python3 scripts/maps_leads.py --dry-run
    python3 scripts/maps_leads.py --purge                           # Places-terms clean-up only

Runs daily in GitHub Actions (.github/workflows/prospect.yml) because the
Claude autopilot's sandbox cannot reach Google's API.

Uses Places API (New) Text Search with a narrow field mask (Essentials +
Pro fields: name, address, phone, website, status, type). Rough cost at Google's
2026 list prices: well under $1/day at the default 8 queries — check your
Google Cloud billing page; Google gives a monthly free allowance.

Google Maps Platform terms: Places content (name, phone, address) may not be
kept as a permanent database; the place_id may. So every Maps lead keeps its
place_id forever, but --purge (run daily) strips the Places-sourced fields
from leads that never became customers after 30 days and marks them dead.
Read the terms yourself before scaling this up:
https://cloud.google.com/maps-platform/terms
"""
import argparse, json, os, re, sys, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crm  # noqa: E402

URL = "https://places.googleapis.com/v1/places:searchText"
FIELDS = ",".join([
    "places.id", "places.displayName", "places.formattedAddress", "places.nationalPhoneNumber",
    "places.websiteUri", "places.businessStatus", "places.primaryTypeDisplayName", "places.googleMapsUri",
])
PURGE_DAYS = 30
# A "website" that is really just a social profile or a directory still means they need a site.
NOT_A_SITE = re.compile(r"(facebook\.com|instagram\.com|yelp\.com|linktr\.ee|nextdoor\.com|business\.site|g\.page)", re.I)


def search(key: str, query: str, page_token: str = "") -> dict:
    body = {"textQuery": query, "pageSize": 20, "regionCode": "US"}
    if page_token:
        body["pageToken"] = page_token
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "X-Goog-Api-Key": key,
        "X-Goog-FieldMask": FIELDS + ",nextPageToken"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"Places API {e.code}: {e.read()[:400]!r}")


def city_of(address: str) -> str:
    # "123 E Main St, Tucson, AZ 85701, USA" → "Tucson"
    parts = [p.strip() for p in (address or "").split(",")]
    return parts[-3] if len(parts) >= 3 else "Tucson"


def purge():
    cut = datetime.now(timezone.utc) - timedelta(days=PURGE_DAYS)
    n = 0
    for lead in crm.all_leads():
        if lead.get("source") != "maps" or lead.get("status") in ("paid", "live", "replied"):
            continue
        made = crm.parse(lead.get("created_at"))
        if made and made < cut and lead.get("business_name") != "(purged)":
            place = (lead.get("maps") or {}).get("place_id", "")
            lead.update({"business_name": "(purged)", "phone": "", "category": "", "city": "",
                         "maps": {"place_id": place}, "status": "dead" if lead["status"] not in crm.TERMINAL else lead["status"]})
            crm.history(lead, f"Places fields purged after {PURGE_DAYS} days (Google terms)", "maps_leads.py")
            crm.save(lead)
            n += 1
    print(f"purged {n}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--purge", action="store_true")
    a = ap.parse_args()
    crm.LEADS.mkdir(parents=True, exist_ok=True)

    purge()
    if a.purge:
        return
    key = os.environ.get("GOOGLE_PLACES_KEY", "")
    if not key:
        print("GOOGLE_PLACES_KEY not set — skipping Maps prospecting")
        return

    s = crm.settings()
    want = int(s.get("maps_new_per_day", 10))
    known = {(l.get("maps") or {}).get("place_id") for l in crm.all_leads()}
    added = 0
    for q in s.get("maps_queries", []):
        if added >= want:
            break
        res = search(key, q)
        for p in res.get("places", []):
            if added >= want:
                break
            if p.get("id") in known or p.get("businessStatus") != "OPERATIONAL":
                continue
            site = p.get("websiteUri", "")
            if site and not NOT_A_SITE.search(site):
                continue  # already has a real website
            if not p.get("nationalPhoneNumber"):
                continue
            name = (p.get("displayName") or {}).get("text", "").strip()
            if not name:
                continue
            city = city_of(p.get("formattedAddress", ""))
            lead = crm.new_lead(
                id=crm.slug(f"{name}-{city}"), source="maps", business_name=name,
                category=(p.get("primaryTypeDisplayName") or {}).get("text", ""), city=city,
                phone=p["nationalPhoneNumber"],
                maps={"place_id": p["id"], "address": p.get("formattedAddress", ""),
                      "maps_url": p.get("googleMapsUri", ""), "social_url": site, "query": q})
            if crm.path(lead["id"]).exists():
                lead["id"] = crm.slug(f"{name}-{city}-{p['id'][-5:]}")
            if a.dry_run:
                print("would add", lead["id"], "|", name, "|", lead["phone"], "|", site or "no site")
            else:
                crm.history(lead, f"found on Google Maps: {q}", "maps_leads.py")
                crm.save(lead)
            known.add(p.get("id"))
            added += 1
    print(f"maps leads added: {added}")


if __name__ == "__main__":
    main()
