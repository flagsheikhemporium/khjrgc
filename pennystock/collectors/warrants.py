# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Warrants: how many the company has issued, at what price and on what terms.

A warrant is a right issued by the company to subscribe for a NEW share at a fixed price. In penny stocks
they are the most common source of dilution: they come bundled with offerings, and their terms reveal the quality of financing.

Two sources:
1. SEC financial data (companyfacts): number and exercise price of warrants, if the company has tagged them
   in the common format. Reliable, but often missing (warrants tagged by class do not show here).
2. Text of the latest 10-K/10-Q: sentences that mention warrants, and dangerous terms
   (price protection, "alternative cashless exercise", pre-funded). Sentences are shown as is.

Fetched only for open signals, the watchlist and Tenbagger Screen companies, and only when a new report
has appeared. EXTRA INFORMATION: does not affect signals.
"""

import datetime as dt
import json
import re

from ..db import db
from ..fetch import FetchError, get, get_json
from .customers import DOC_URL, html_to_text, sentences

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
FORMS = ("10-K", "10-Q", "20-F", "40-F", "10-KT")
FACT_FORMS = ("10-K", "10-Q", "20-F", "40-F", "10-KT", "10-K/A", "10-Q/A")
XBRL = {
    "outstanding": ("ClassOfWarrantOrRightOutstanding", "shares"),
    "called": ("ClassOfWarrantOrRightNumberOfSecuritiesCalledByWarrantsOrRights", "shares"),
    "price": ("ClassOfWarrantOrRightExercisePriceOfWarrantsOrRights1", "USD/shares"),
}

WARRANT = re.compile(r"\bwarrants?\b", re.I)
# Boilerplate about accounting standards ("ASU 2017-11 ... down round features") says nothing about the company's own terms
ACCOUNTING = re.compile(r"\b(ASU|Accounting Standards Update|ASC \d|FASB|recently (?:issued|adopted)|not yet adopted)\b", re.I)
TERMS = {
    "alt_cashless": re.compile(r"\balternative cashless exercise\b", re.I),
    "ratchet": re.compile(r"\b(full[- ]ratchet|ratchet|price[- ]protection|down[- ]round (?:provision|protection|feature)s?"
                          r" (?:was|were|has been|had been) triggered|exercise price (?:of the warrants )?(?:was|were|has been|"
                          r"will be|shall be) (?:reduced|reset|lowered|adjusted downward))\b", re.I),
    "prefunded": re.compile(r"\bpre-?funded warrants?\b", re.I),
    "inducement": re.compile(r"\b(warrant inducement|inducement letters?|induce(?:ment)? (?:the )?(?:holders? )?to exercise)\b", re.I),
    "liability": re.compile(r"\bwarrant liabilit(?:y|ies)\b|\bchange in (?:the )?fair value of (?:the )?warrants?\b", re.I),
    "redeem": re.compile(r"\bredeem\w*\b[^.;]{0,160}\$\s?0\.01\b|\$\s?0\.01 per warrant", re.I),
}
NUM = r"(\d[\d,]*(?:\.\d+)?)(\s*million)?"
PRICE = r"exercise price (?:of |equal to |per share of )?\$\s?(\d[\d,]*\.?\d*)"
# Full stops are allowed inside a sentence (abbreviations, decimals), hence [^;] and not [^.;]
PAIRS = [
    # "warrants [to certain affiliates of X Inc.] to purchase up to 1,500,000 shares ... exercise price of $7.00"
    re.compile(r"warrants?\b[^;]{0,200}?\bto (?:purchase|acquire) (?:up to |an aggregate of |a total of |approximately )?"
               + NUM + r" (?:shares|ordinary shares|common shares|American Depositary Shares|ADSs)[^;]{0,200}?" + PRICE,
               re.I),
    re.compile(NUM + r" (?:public |private |placement |common |outstanding |series [a-z] |pre-funded )*warrants?"
               r"[^;]{0,160}?" + PRICE, re.I),
]
# A generic list ("splits, distributions of shares, warrants or share rights") says nothing about the company's own warrants
GENERIC = re.compile(r"\bwarrants? or (?:share |other )?rights\b|\b(?:shares|options|rights),? warrants\b", re.I)


# Convertible notes: debt that turns into shares. A variable conversion price (% of the lowest price) = toxic
CONV = re.compile(r"\bconvertible (?:senior |secured |unsecured |subordinated |promissory |exchangeable |term )*"
                  r"(?:notes?|debentures?|bonds?|loans?|debt)\b|\bconvertible preferred\b", re.I)
VARIABLE = re.compile(r"\bvariable conversion price\b|\b\d{2}(?:\.\d+)?\s?% of the (?:lowest|average)\b|"
                      r"\b(?:lowest|average) (?:daily |closing |trading )?(?:VWAP|volume[- ]weighted average price|"
                      r"trading price|closing (?:bid )?price)s? (?:during|over|for) the \w+ (?:\(\d+\) )?(?:consecutive )?"
                      r"trading days?", re.I)
CONV_PRICE = re.compile(r"conversion price (?:of |equal to |per share of )?\$\s?(\d[\d,]*\.?\d*)", re.I)
PRINCIPAL = [re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(million)?\s+(?:in )?(?:aggregate )?(?:original )?principal amount",
                        re.I),
             re.compile(r"principal (?:amount|balance) of \$\s?(\d[\d,]*(?:\.\d+)?)\s*(million)?", re.I)]
CONVERTS = re.compile(r"\bconver(?:t|sion)", re.I)
# ATM program: the company sells new shares directly into the market through a sales agent
ATM = re.compile(r"\bat[- ]the[- ]market\b|\bATM (?:offering|program|facility|agreement|sales)\b|"
                 r"\b(?:equity distribution|open market sale|controlled equity offering)(?:SM)? (?:sales )?agreement\b", re.I)
UPTO = re.compile(r"(?:up to|aggregate (?:offering|gross sales) price of(?: up to)?) (?:an aggregate of )?"
                  r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(million)?", re.I)
REMAIN = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(million)?\s+(?:of [^;]{0,60}?)?"
                    r"(?:remain(?:s|ed|ing)? available|was available|remained unsold|remain(?:s|ed)? unsold)", re.I)


def _num(s: str, million: str = None) -> float:
    v = float(s.replace(",", ""))
    return v * 1_000_000 if million and million.strip() else v


def extract(text: str) -> dict:
    """Returns {mentions, terms: [keys], pairs: [[count, price]], sentences: [sentences]}."""
    terms, pairs, picked, mentions = set(), [], [], 0
    for s in sentences(text):
        s = s.strip()
        if not WARRANT.search(s):
            continue
        generic = bool(GENERIC.search(s))
        mentions += 0 if generic else 1
        if len(s) > 900:
            continue
        hits = set() if ACCOUNTING.search(s) else {k for k, rx in TERMS.items() if rx.search(s)}
        terms |= hits
        found = []
        for rx in PAIRS:
            for m in rx.finditer(s):
                try:
                    n, price = _num(m.group(1), m.group(2)), float(m.group(3).replace(",", "").rstrip("."))
                except ValueError:
                    continue
                if 1990 <= n <= 2040 and "," not in m.group(1) and not m.group(2):
                    continue   # a year ("In 2024 warrants ..."), not a count
                if 100 <= n <= 5e10 and 0 < price < 10_000:
                    found.append([n, price])
        for pr in found:
            if pr not in pairs:
                pairs.append(pr)
        # Sentences to show: dangerous terms first, then counts and prices, then "outstanding"
        # Other warrant sentences come last, generic lists not at all
        rank = 0 if hits & {"alt_cashless", "ratchet"} else 1 if hits else 2 if found else \
            3 if re.search(r"\boutstanding\b", s, re.I) else None if generic else 4
        if rank is not None and not any(s[:120].lower() == p[1][:120].lower() for p in picked):
            picked.append((rank, s))
    picked.sort(key=lambda x: x[0])
    return {"mentions": mentions, "terms": sorted(terms), "pairs": pairs[:12], "sentences": [s for _r, s in picked[:6]],
            "conv": extract_convertibles(text), "atm": extract_atm(text)}


def _money(m) -> float:
    try:
        return _num(m.group(1), m.group(2))
    except ValueError:
        return None


def _keep(picked: list, rank: int, s: str) -> None:
    if not any(s[:120].lower() == p[1][:120].lower() for p in picked):
        picked.append((rank, s))


def extract_convertibles(text: str) -> dict:
    """Convertible notes: mentions, variable conversion price, fixed conversion prices and largest principal."""
    mentions, variable, prices, principal, picked = 0, False, [], None, []
    for s in sentences(text):
        s = s.strip()
        var_hit = bool(VARIABLE.search(s) and CONVERTS.search(s))   # "The note is convertible at 80% of the lowest ..."
        if not (CONV.search(s) or var_hit) or ACCOUNTING.search(s):
            continue
        mentions += 1
        if len(s) > 900:
            continue
        var = var_hit
        variable |= var
        ps = []
        for m in CONV_PRICE.finditer(s):
            try:
                p = float(m.group(1).replace(",", "").rstrip("."))
            except ValueError:
                continue
            if 0 < p < 10_000:
                ps.append(p)
        prices += [p for p in ps if p not in prices]
        amts = [a for rx in PRINCIPAL for a in (_money(m) for m in rx.finditer(s)) if a and a >= 10_000]
        if amts:
            principal = max(principal or 0, max(amts))
        _keep(picked, 0 if var else 1 if ps or amts else 2, s)
    picked.sort(key=lambda x: x[0])
    return {"mentions": mentions, "variable": variable, "prices": prices[:6], "principal": principal,
            "sentences": [s for _r, s in picked[:5]]}


def extract_atm(text: str) -> dict:
    """ATM program: mentions, program size ("up to $50 million") and the amount remaining."""
    mentions, capacity, remaining, picked = 0, None, None, []
    for s in sentences(text):
        s = s.strip()
        if not ATM.search(s) or ACCOUNTING.search(s) or not re.search(r"\b(shares|stock|ADSs?|securities)\b", s, re.I):
            continue
        mentions += 1
        if len(s) > 900:
            continue
        caps = [a for a in (_money(m) for m in UPTO.finditer(s)) if a and a >= 100_000]
        rem = [a for a in (_money(m) for m in REMAIN.finditer(s)) if a is not None]
        if caps:
            capacity = max(capacity or 0, max(caps))
        if rem and remaining is None:
            remaining = rem[0]
        _keep(picked, 0 if caps or rem else 1, s)
    picked.sort(key=lambda x: x[0])
    return {"mentions": mentions, "capacity": capacity, "remaining": remaining, "sentences": [s for _r, s in picked[:4]]}


def parse_facts(data: dict, today: dt.date = None) -> dict:
    """Latest number and exercise price of warrants from financial data (under 18 months old only)."""
    today = today or dt.date.today()
    cutoff = (today - dt.timedelta(days=550)).isoformat()
    gaap = ((data or {}).get("facts") or {}).get("us-gaap") or {}
    out = {}
    for key, (tag, unit) in XBRL.items():
        rows = [e for e in (gaap.get(tag) or {}).get("units", {}).get(unit, [])
                if e.get("end") and e.get("val") is not None and (e.get("form") or "").startswith(FACT_FORMS)]
        if not rows:
            continue
        best = max(rows, key=lambda e: (e["end"], e.get("filed") or ""))
        if best["end"] >= cutoff:
            out[key] = float(best["val"])
            out["end"] = max(out.get("end") or "", best["end"])
    return out


def _scope(conn) -> list:
    rows = conn.execute(
        """
        SELECT cik FROM signals WHERE status IN ('waiting', 'open')
        UNION SELECT cik FROM watchlist
        UNION SELECT cik FROM track_screen WHERE track = 'X' AND passed = 1
        """).fetchall()
    return [r[0] for r in rows if r[0]]


PARSE_VERSION = 3   # Raise when the parsing changes: everything is then read again


def collect(limit: int = 60):
    today = dt.date.today().isoformat()
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'warrants_version'").fetchone()
        if int(row[0] if row else 1) < PARSE_VERSION:
            conn.execute("DELETE FROM warrant_notes")
            conn.execute("INSERT INTO settings (key, value, updated) VALUES ('warrants_version', ?, strftime('%s','now')) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated = excluded.updated",
                         (str(PARSE_VERSION),))
        todo = []
        for cik in _scope(conn):
            f = conn.execute(
                f"SELECT accession, form, filed, primary_doc FROM sub_filings WHERE cik = ? AND form IN "
                f"({','.join('?' * len(FORMS))}) AND primary_doc IS NOT NULL ORDER BY filed DESC LIMIT 1",
                (cik, *FORMS)).fetchone()
            if not f:
                continue
            have = conn.execute("SELECT accession FROM warrant_notes WHERE cik = ?", (cik,)).fetchone()
            if have and have[0] == f["accession"]:
                continue
            todo.append((cik, dict(f)))
    saved = 0
    for cik, f in todo[:limit]:
        try:
            raw = get(DOC_URL.format(cik=cik, acc=f["accession"].replace("-", ""), doc=f["primary_doc"]),
                      max_bytes=60_000_000, timeout=120)
        except FetchError:
            continue   # retried in the next run
        res = extract(html_to_text((raw or b"").decode("utf-8", errors="replace")))
        try:
            facts = parse_facts(get_json(FACTS_URL.format(cik=cik), max_bytes=200_000_000))
        except (FetchError, ValueError):
            facts = {}
        with db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO warrant_notes (cik, accession, form, filed, xbrl, mentions, terms, pairs, "
                "sentences, fetched, conv, atm) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cik, f["accession"], f["form"], f["filed"], json.dumps(facts), res["mentions"],
                 json.dumps(res["terms"]), json.dumps(res["pairs"]), json.dumps(res["sentences"], ensure_ascii=False),
                 today, json.dumps(res["conv"], ensure_ascii=False), json.dumps(res["atm"], ensure_ascii=False)))
        saved += 1
    return saved, f"{saved} reports read, {max(0, len(todo) - limit)} in queue"
