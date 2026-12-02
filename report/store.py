# -*- coding: utf-8 -*-
"""Master store: /workspace/projects/nico-boats/data/listings.json (+ listings.csv).
One record per boat, stable id "<source>:<listing id>". Missing values are the string "N/A".
Merging rules: new id -> first_seen=today; known id -> fields refreshed, last_seen=today, price change
appended to price_history; active id not seen today (and its source succeeded today) -> status=removed, except ScanMarket-origin tutti/anibis ads when
their site is read directly again (-> confirmation = non confirmé). ScanMarket-origin ads carry sm_scraped + confirmation (frais / non confirmé)."""
import csv, json, re
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
STORE = PROJECT / "data" / "listings.json"
CSV = PROJECT / "data" / "listings.csv"
NA = "N/A"
CAT_LABEL = {"sail": "Sailboats", "motor": "Motorboats (cabin)", "open": "Open boats & day-cruisers",
             "inflatable": "Inflatables & RIBs", "small": "Dinghies, rowing & small boats", "other": "Other"}
FIELDS = ["id", "source", "source_listing_id", "url", "title", "category", "category_label", "brand", "model", "year",
          "price_chf", "price_label", "length_m", "width_m", "engine_type", "engine_brand", "engine_model", "hp", "kw",
          "fuel", "hours", "sail_area_m2", "berths", "material", "trailer", "mooring_included", "condition",
          "licence_leman", "town", "canton", "postcode", "region", "lat", "lon", "geo_precision",
          "distance_km_from_geneva", "distance_method", "seller_type", "posted_date", "photo_url", "thumb_url",
          "description_excerpt", "first_seen", "last_seen", "status", "removed_on", "sent_in_digest",
          "price_changed_on", "previous_price_chf", "price_history", "also_listed", "via_scanmarket", "collecte",
          "sm_scraped", "confirmation", "via_alert", "alert_seen"]

ALERT_FRESH_DAYS = 7      # Ricardo alert e-mails (report/alerts.py)
SM_FRESH_DAYS = 3    # keep in step with collect.SM_FRESH_DAYS
FRESH, UNCONFIRMED = "frais", "non confirmé"

def _age(day, today):
    import datetime
    try:
        return (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(str(day)[:10])).days
    except Exception:
        return None

def confirmation_for(rec, today):
    """ScanMarket-origin or alert-origin ads only: "frais" if ScanMarket itself read the ad within the last SM_FRESH_DAYS
    days, or a Ricardo alert e-mail mentioned it within ALERT_FRESH_DAYS days; else "non confirmé" (shown on the site, never
    in the digest). Ads read directly: N/A."""
    sm, al = rec.get("via_scanmarket") is True, rec.get("via_alert") is True
    if not sm and not al: return NA
    a = _age(rec.get("sm_scraped"), today) if sm else None
    b = _age(rec.get("alert_seen"), today) if al else None
    if a is not None and a <= SM_FRESH_DAYS: return FRESH
    if b is not None and b <= ALERT_FRESH_DAYS: return FRESH
    return UNCONFIRMED

def _num(v):
    try:
        return float(v)
    except Exception:
        return None

def normalise(r):
    """raw collector row -> store record (all FIELDS, N/A for missing)."""
    o = {k: NA for k in FIELDS}
    o.update({"id": r["id"], "source": r["source"], "source_listing_id": r["id"].split(":", 1)[1], "url": r["url"],
              "title": r["title"], "category": r["category"], "category_label": CAT_LABEL.get(r["category"], r["category"]),
              "price_chf": r.get("price_chf"), "price_label": r.get("price_label")})
    for k in ["brand", "model", "year", "length_m", "width_m", "engine_type", "engine_brand", "engine_model", "fuel", "hours",
              "sail_area_m2", "berths", "material", "trailer", "mooring_included", "condition", "town", "canton", "postcode",
              "region", "lat", "lon", "geo_precision", "distance_method", "seller_type", "via_scanmarket", "collecte", "sm_scraped", "via_alert", "alert_seen"]:
        if r.get(k) not in (None, "", []): o[k] = r[k]
    if r.get("distance_km") is not None: o["distance_km_from_geneva"] = r["distance_km"]
    o["posted_date"] = r.get("posted") or NA
    o["photo_url"] = r.get("photo") or r.get("thumb") or NA
    o["thumb_url"] = r.get("thumb") or r.get("photo") or NA
    desc = re.sub(r"\s+", " ", r.get("snippet") or "").strip()
    desc = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[email hidden]", desc)                      # public repo: no contact details
    desc = re.sub(r"(\+41|0041|\b0)[\s./-]?\d{2}[\s./-]?\d{3}[\s./-]?\d{2}[\s./-]?\d{2}\b", "[phone hidden]", desc)
    desc = re.sub(r"(?<!\d)(?:\+|00)\d{2}[\s./-]?\d[\d\s./-]{7,14}\d(?!\d)", "[phone hidden]", desc)   # international numbers
    o["description_excerpt"] = desc[:500] or NA
    hp, kw = _num(r.get("hp")), _num(r.get("kw"))
    eng = r.get("engine") or ""
    if hp is None and kw is None and eng:
        m = re.match(r"([\d.]+)\s*(CV|PS|HP|kW)", eng)
        if m:
            if m.group(2) == "kW": kw = float(m.group(1))
            else: hp = float(m.group(1))
    if hp is None and kw is not None: hp = round(kw / 0.7355, 1)
    if kw is None and hp is not None: kw = round(hp * 0.7355, 1)
    if hp is not None: o["hp"], o["kw"] = hp, kw
    if r.get("sail_area_raw") and o["sail_area_m2"] == NA:
        m = re.search(r"([\d.]+)", r["sail_area_raw"])
        if m: o["sail_area_m2"] = float(m.group(1))
    # indicative licence need on the Swiss Leman (OFT: motor > 10 CV on Lake Geneva; sail > 15 m2)
    lic = NA
    if hp is not None: lic = "yes (>10 CV)" if hp > 10 else "no (≤10 CV)"
    if _num(o["sail_area_m2"]) and _num(o["sail_area_m2"]) > 15: lic = "yes (sail >15 m²)"
    o["licence_leman"] = lic
    if r.get("also_listed"): o["also_listed"] = [{"source": a["source"], "url": a["url"]} for a in r["also_listed"]]
    for k in FIELDS:
        if o[k] is None or o[k] == "" or o[k] == []: o[k] = NA
    return o

def load():
    if STORE.exists():
        st = json.loads(STORE.read_text())
        for rec in st["records"].values():
            for k in FIELDS: rec.setdefault(k, NA)
        return st
    return {"schema_version": 1, "updated": None, "sources": {}, "records": {}}

def merge(store, rows, status, today):
    recs = store["records"]; seen = set(); changes = []
    for r in rows:
        n = normalise(r); seen.add(n["id"])
        old = recs.get(n["id"])
        if old is None:
            n.update({"first_seen": today, "last_seen": today, "status": "active", "removed_on": NA, "sent_in_digest": NA,
                      "price_changed_on": NA, "previous_price_chf": NA, "price_history": [{"date": today, "price_chf": n["price_chf"]}]})
            n["confirmation"] = confirmation_for(n, today)
            recs[n["id"]] = n
        else:
            keep = {k: old.get(k, NA) for k in ["first_seen", "sent_in_digest", "price_history", "price_changed_on", "previous_price_chf"]}
            if old.get("price_chf") != n["price_chf"]:
                keep["price_history"] = (old.get("price_history") or []) + [{"date": today, "price_chf": n["price_chf"]}]
                keep["previous_price_chf"], keep["price_changed_on"] = old.get("price_chf"), today
                changes.append(n["id"])
            # never lose a value we had before because today's parse missed it
            for k in FIELDS:
                if n.get(k) == NA and old.get(k, NA) != NA and k not in ("removed_on",): n[k] = old[k]
            n.update(keep); n.update({"last_seen": today, "status": "active", "removed_on": NA})
            if n.get("via_scanmarket") is not True:      # read directly now: no ScanMarket caveat any more
                n["sm_scraped"] = NA
            n["confirmation"] = confirmation_for(n, today)
            recs[n["id"]] = n
    ok_sources = {s for s, v in status.items() if v.get("ok")}
    # Through ScanMarket (tutti / anibis fallback) a complete pass only covers what ScanMarket indexes (~550 of the
    # ~1060 tutti ads on 2026-11-23), so an ad is marked removed only if an earlier ScanMarket pass had it.
    via_sm = {s for s, v in status.items() if v.get("via") == "scanmarket"}
    removed = []
    for k, v in recs.items():
        if k not in seen and v["status"] == "active" and v["source"] in ok_sources:
            if v["source"] in via_sm and v.get("via_scanmarket") is not True: continue
            if v.get("via_alert") is True and v.get("via_scanmarket") is not True:
                continue          # known only from an alert e-mail: absence from today's files proves nothing; it just ages (non confirmé)
            if v.get("via_scanmarket") is True and v["source"] not in via_sm:
                # ScanMarket-origin ad whose site (tutti / anibis) is read directly again today and does not list it: ScanMarket
                # often keeps ads that are already deleted. Do not flip it to "removed" on that evidence alone; mark it
                # "non confirmé" (hidden from the digest) so it is neither counted as new nor lost.
                v["confirmation"] = UNCONFIRMED; continue
            v["status"], v["removed_on"] = "removed", today; removed.append(k)
    for k, v in recs.items():
        if v.get("status") == "active" and (v.get("via_scanmarket") is True or v.get("via_alert") is True) and k not in seen and v.get("confirmation") != UNCONFIRMED:
            v["confirmation"] = confirmation_for(v, today)      # not read today: ages with the date ScanMarket last read it
    store["updated"] = today; store["sources"] = status
    return changes, removed

def save(store):
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(store, ensure_ascii=False, indent=1))
    with CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS); w.writeheader()
        for r in sorted(store["records"].values(), key=lambda x: (x["category"], x["price_chf"] if isinstance(x["price_chf"], (int, float)) else 1e9)):
            row = dict(r)
            row["also_listed"] = " ".join(a["url"] for a in r.get("also_listed") or [] if isinstance(a, dict)) or NA
            row["price_history"] = "; ".join(f"{p['date']}={p['price_chf']}" for p in r.get("price_history") or []) or NA
            w.writerow(row)
