# -*- coding: utf-8 -*-
"""Daily source health: data/health.json (committed with data/ by publish_and_send.sh).

Per source: ok / blocked / raw (ads seen) / kept (boats kept before the global filter) / mode (direct or scanmarket) /
attempts / error, plus change versus the previous day IN THE SAME MODE, and flags:
  down        the source failed (or a ScanMarket pass was incomplete)
  zero        the source answered but gave 0 ads
  drop_gt30   raw (or kept) fell by more than 30 % versus the previous day in the same mode
  fallback    tutti / anibis could not be read directly today (ScanMarket used instead)
Also the ScanMarket pass and Fundorama's public /api/health (one request a day; informational: Fundorama is not a source).
Known permanent walls (facebook_marketplace, swissboat.ch) are listed but never flagged."""
import json, time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
HEALTH = PROJECT / "data" / "health.json"
ACTIVE = ["tutti", "anibis", "bateau24", "lakeboat", "petitesannonces", "aquaboat", "ricardo"]
WALLS = ["facebook_marketplace", "swissboat.ch"]
LABEL = {"tutti": "tutti.ch", "anibis": "anibis.ch", "bateau24": "bateau24.ch", "lakeboat": "lakeboat.ch",
         "petitesannonces": "petitesannonces.ch", "aquaboat": "aquaboat.ch", "ricardo": "ricardo.ch (via ScanMarket)"}
HISTORY_DAYS = 40
DROP = 0.30
FUNDORAMA = "https://fundorama.ch/api/health"
UA = "nico-boats-digest/1.0 (+https://github.com/Gael7777/nico-boats; one status read per day)"

def load():
    try:
        return json.loads(HEALTH.read_text())
    except Exception:
        return {}

def fundorama_status():
    """One GET of Fundorama's public status endpoint (its robots.txt disallows /api/ for crawlers: a single status read a day,
    accepted by Gael on 2026-12-02; informational only, Fundorama is not used as a source)."""
    import requests
    try:
        r = requests.get(FUNDORAMA, headers={"User-Agent": UA}, timeout=15)
        if r.status_code != 200:
            return {"ok": False, "error": f"HTTP {r.status_code}"}
        d = r.json()
        return {"ok": True, "status": d.get("status"), "fresh": d.get("daten", {}).get("frisch"),
                "data_age_min": d.get("daten", {}).get("alter_min"), "last_crawl": d.get("crawler", {}).get("letzter_lauf"),
                "egress": d.get("crawler", {}).get("egress"), "total": d.get("total")}
    except Exception as e:
        return {"ok": False, "error": str(e)[:120]}

def _mode(src, st):
    return "scanmarket" if st.get("via") == "scanmarket" else "direct"

def build(today, status, kept_counts, fundorama=None, prev_doc=None):
    prev_doc = prev_doc if prev_doc is not None else load()
    hist = [h for h in prev_doc.get("history", []) if h.get("date") != today]
    prev = hist[-1] if hist else None
    sources, flags = {}, []
    for src in ACTIVE + WALLS:
        st = status.get(src) or {}
        e = {"ok": bool(st.get("ok")), "mode": _mode(src, st) if src in ACTIVE else "none",
             "blocked": bool(st.get("blocked")) or (src in WALLS) or (src == "ricardo" and st.get("probe_http") == 403 and not st.get("ok")),
             "raw": st.get("raw"), "kept": kept_counts.get(src), "attempts": st.get("attempts"),
             "blocked_attempts": st.get("blocked_attempts"), "error": st.get("error")}
        if src in ("tutti", "anibis"):
            e["fallback"] = e["mode"] == "scanmarket"
            e["direct_error"] = st.get("direct_error")
        if src == "ricardo":
            e["probe_http"] = st.get("probe_http")
        f = []
        if src in ACTIVE:
            if not e["ok"]:
                f.append("down")
            elif (e["raw"] or 0) == 0:
                f.append("zero")
            if src in ("tutti", "anibis") and e.get("fallback"):
                f.append("fallback")
            p = ((prev or {}).get("sources") or {}).get(src) or {}
            if p.get("mode") == e["mode"] and p.get("ok"):
                for k in ("raw", "kept"):
                    if isinstance(p.get(k), (int, float)) and p[k] >= 20 and isinstance(e.get(k), (int, float)) and e[k] < (1 - DROP) * p[k]:
                        f.append("drop_gt30"); e["change_" + k + "_pct"] = round(100 * (e[k] - p[k]) / p[k], 1); e["prev_" + k] = p[k]; break
                for k in ("raw", "kept"):
                    if isinstance(p.get(k), (int, float)) and p[k] and isinstance(e.get(k), (int, float)) and "change_" + k + "_pct" not in e:
                        e["change_" + k + "_pct"] = round(100 * (e[k] - p[k]) / p[k], 1)
        e["flags"] = f
        sources[src] = e
        for x in f:
            flags.append({"source": src, "flag": x})
    texts = []
    for fl in flags:
        s_, x = fl["source"], fl["flag"]; e = sources[s_]
        if x == "down": texts.append(f"{LABEL[s_]} : non lu ({(e.get('error') or 'échec')[:90]})")
        elif x == "zero": texts.append(f"{LABEL[s_]} : 0 annonce lue")
        elif x == "drop_gt30":
            k = "raw" if "change_raw_pct" in e and e.get("change_raw_pct", 0) < -30 else "kept"
            texts.append(f"{LABEL[s_]} : {e['change_' + k + '_pct']:+.0f} % par rapport à hier ({e['prev_' + k]} → {e[k]})".replace("-", "−"))
        elif x == "fallback": texts.append(f"{LABEL[s_]} : lecture directe bloquée, repli ScanMarket")
    sm = status.get("_scanmarket") or {}
    doc = {"date": today, "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "sources": sources, "flags": flags, "flags_text": texts,
           "scanmarket": {k: sm.get(k) for k in ("fetched_at", "complete", "error", "by_source", "per_source", "reused_cache",
                                                  "rows", "rows_fresh", "skipped_stale", "dropped_ended", "dropped_not_boat", "dropped_price")} if sm else None,
           "ricardo_alerts": status.get("_alerts") or None,
           "fundorama": fundorama if fundorama is not None else prev_doc.get("fundorama"),
           "thresholds": {"fresh_days_scanmarket": 3, "drop_flag_pct": int(DROP * 100)}}
    hist.append({"date": today, "sources": {s: {k: sources[s].get(k) for k in ("ok", "mode", "raw", "kept")} for s in ACTIVE}})
    doc["history"] = hist[-HISTORY_DAYS:]
    return doc

def save(doc):
    HEALTH.parent.mkdir(parents=True, exist_ok=True)
    HEALTH.write_text(json.dumps(doc, ensure_ascii=False, indent=1))
