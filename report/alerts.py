"""Ricardo saved-search alert e-mails -> ricardo ad ids (+ title / price when present).

The daily routine dumps each new Ricardo alert e-mail as a text file OUTSIDE the repository (the mails carry a private
address):   /workspace/nico-boats-alerts/ricardo/<ISO-timestamp>_<message_id>.txt     (override: env NICO_ALERTS_DIR)

This module only extracts what is public on ricardo.ch: the ad id, a clean ad URL, a title and a price when they sit next
to the link. It never stores an e-mail address, a tracking query string, a message id or any other text of the mail.

!!! Written WITHOUT a real alert e-mail to look at. Check it against the first real one (python3 report/alerts.py --check)
    and fix the title / price heuristics if needed. URL extraction is the part meant to be robust: any
    ricardo.ch/<fr|de|it|en>/a/<slug>-<id>/ link, plain, URL-encoded, inside a redirect parameter, or in HTML / markdown."""
import datetime, html, os, re, sys, urllib.parse
from pathlib import Path

ALERT_DIR = Path(os.environ.get("NICO_ALERTS_DIR") or "/workspace/nico-boats-alerts/ricardo")
ALERT_WINDOW_DAYS = 14        # files older than this are ignored (the ad is aged out by store.confirmation_for)
ALERT_FRESH_DAYS = 7          # an ad mentioned by an alert within this many days is "frais" (alerts fire when an ad is new)

# ricardo.ch/de/a/motorboot-bella-561-ht-1334917230/  (slug optional, 6-12 digit id at the end of the last path segment)
AD_RE = re.compile(r"ricardo\.ch/(fr|de|it|en)/a/((?:[a-z0-9%-]*?-)?(\d{6,12}))(?=[/?#&\"'<>\s)\]]|$)", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PRICE_RE = re.compile(r"(?:CHF|Fr\.?|SFr\.?)\s*([\d][\d’'.,\s]*\d|\d)(?:\.[–-]|\.-|\.–)?|(\d[\d’'.,]*)\.[–-]", re.I)
JUNK = re.compile(r"(chf|ricardo|suchabo|such-?abo|abo\b|abonnement|désabonn|abmeld|unsubscribe|anzeigen|voir (l’|l')?annonce|"
                  r"zum inserat|jetzt|http|www\.|©|newsletter|mein konto|mon compte|neue (inserate|angebote)|nouvelles? annonces?|"
                  r"enchère|auktion|sofort|achat immédiat|\d+\s*(gebote|offres?|enchères?)|noch \d|encore \d|endet|se termine)", re.I)

def _unwrap(text):
    """Decode HTML entities, then URL-decode up to twice so ricardo links hidden in redirect parameters show up."""
    t = html.unescape(text)
    for _ in range(2):
        u = urllib.parse.unquote(t)
        if u == t: break
        t = u
    return t

def _clean(s):
    s = EMAIL_RE.sub("", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"[\[\]()*_>|]+", " ", s)
    return re.sub(r"\s+", " ", s).strip(" -–:·•")

def _slug_title(slug):
    s = re.sub(r"-?\d{6,12}$", "", slug).replace("-", " ").strip()
    return s[:1].upper() + s[1:] if s else ""

def _to_int(txt):
    d = re.sub(r"[^\d]", "", txt.split(".")[0] if re.search(r"\.\d{2}$", txt) else txt)
    try:
        v = int(d)
    except ValueError:
        return None
    return v if 0 < v < 1_000_000 else None

def parse_text(text):
    """-> {id: {"id", "url", "title", "price_chf"}} for one e-mail text."""
    text = _unwrap(text)
    lines = text.splitlines()
    out = {}
    for i, line in enumerate(lines):
        for m in AD_RE.finditer(line):
            lang, slug, lid = m.group(1).lower(), m.group(2).lower(), m.group(3)
            if lid in out and out[lid].get("title"): continue
            url = f"https://www.ricardo.ch/{lang}/a/{re.sub(r'[^a-z0-9-]', '', slug)}/"      # no query string, no tracking token
            title, tline = None, None
            md = re.search(r"\[([^\]]{5,160})\]\([^)]*" + re.escape(lid), line)               # markdown [title](url)
            if md: title = _clean(md.group(1))
            if not title or JUNK.search(title):
                title = None
                for j in range(i - 1, max(i - 4, -1), -1):                                     # nearest plain line above the link
                    c = _clean(lines[j])
                    if 6 <= len(c) <= 160 and not JUNK.search(c) and not c.isdigit():
                        title, tline = c, j; break
            price = None
            nxt = next((k for k in range(i + 1, len(lines)) if AD_RE.search(lines[k])), len(lines))
            prv = next((k for k in range(i - 1, -1, -1) if AD_RE.search(lines[k])), -1)
            below = [i] + list(range(i + 1, min(nxt, i + 6)))
            above = list(range(i - 1, max(prv, i - 4), -1))
            # layout "title / price / link": the price sits between the title line and the link; otherwise below / beside it
            order = (list(range(tline, i)) + below + above) if tline is not None else (below + above)
            for j in order:
                pm = PRICE_RE.search(AD_RE.sub(" ", lines[j]))
                if pm:
                    price = _to_int(pm.group(1) or pm.group(2))
                    if price: break
            out[lid] = {"id": lid, "url": url, "title": title or _slug_title(slug) or f"Annonce Ricardo {lid}", "price_chf": price,
                        "title_from_slug": not title}
    return out

def _file_day(p):
    m = re.match(r"(\d{4}-\d{2}-\d{2})", p.name)
    if m: return m.group(1)
    return datetime.date.fromtimestamp(p.stat().st_mtime).isoformat()

def read_alerts(today, directory=None, window_days=ALERT_WINDOW_DAYS):
    """All ricardo ads mentioned by an alert file of the last window_days days. -> (list of dicts, stats).
    Each dict: id, url, title, price_chf, alert_seen (latest file day mentioning it), title_from_slug."""
    d = Path(directory) if directory else ALERT_DIR
    stats = {"dir_exists": d.is_dir(), "files": 0, "files_in_window": 0, "ads": 0, "files_without_ad": 0}
    if not d.is_dir(): return [], stats
    t0 = datetime.date.fromisoformat(today)
    ads = {}
    for p in sorted(d.glob("*.txt")):
        stats["files"] += 1
        day = _file_day(p)
        try:
            if (t0 - datetime.date.fromisoformat(day)).days > window_days: continue
            found = parse_text(p.read_text(errors="replace"))
        except Exception:
            continue
        stats["files_in_window"] += 1
        if not found: stats["files_without_ad"] += 1
        for lid, a in found.items():
            old = ads.get(lid)
            if old is None or day >= old["alert_seen"]:
                a = dict(a, alert_seen=day)
                if old:                                   # keep a better title / price from an older mail
                    if a["title_from_slug"] and not old["title_from_slug"]: a["title"], a["title_from_slug"] = old["title"], False
                    if a["price_chf"] is None: a["price_chf"] = old["price_chf"]
                ads[lid] = a
    stats["ads"] = len(ads)
    return list(ads.values()), stats

if __name__ == "__main__":
    # python3 report/alerts.py --check [file-or-dir]   : print what would be extracted (ids / titles / prices only)
    target = Path(sys.argv[2]) if len(sys.argv) > 2 else ALERT_DIR
    today = datetime.date.today().isoformat()
    if target.is_file():
        for a in parse_text(target.read_text(errors="replace")).values(): print(a)
    else:
        ads, st = read_alerts(today, target, window_days=3650)
        print(st)
        for a in ads: print(a)
