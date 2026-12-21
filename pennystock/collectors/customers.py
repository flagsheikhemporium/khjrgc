# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Customer concentration: sentences in the latest 10-K/20-F that state a customer's share of sales.

US accounting standards require disclosing customers that account for at least 10% of revenue.
The name is not always given ("Customer A"). Fetched only for open signals, the watchlist and today's
Tenbagger Screen companies (the reports are large). The text search is indicative: sentences are shown as is
so that you can check them yourself. EXTRA INFORMATION, does not affect signals.
"""

import datetime as dt
import html
import json
import re

from ..db import db
from ..fetch import FetchError, get

DOC_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"
FORMS = ("10-K", "10-K/A", "20-F", "40-F", "10-KT")
WHO = re.compile(r"\b(customers?|clients?|distributors?|accounted for|represented|comprised)\b", re.I)
SPLIT = re.compile(r"(?<=[.;])\s+(?=[A-Z(])")
CONTEXT = re.compile(r"\b(revenue|revenues|sales|net sales|net revenue)\b", re.I)
PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s?%")
NOISE = re.compile(r"\b(interest rate|income tax|discount rate|gross margin|ownership|voting|dividend|warrants?)\b", re.I)


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<ix:header>.*?</ix:header>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw))


# An abbreviation at the end of a piece ("Blue Owl Capital Inc.", "U.S.") does not end a sentence: join with the next
ABBREV = re.compile(r"(?:\b(?:Inc|Corp|Co|Ltd|Ltda|No|Nos|Mr|Mrs|Ms|Dr|St|Jr|Sr|vs|approx|Messrs)|"
                    r"\b[A-Z](?:\.[A-Z])+)\.$")


def sentences(text: str) -> list:
    """Sentences from text. Linear even for long tables without full stops."""
    out = []
    for part in SPLIT.split(text):
        if out and ABBREV.search(out[-1]) and len(out[-1]) < 2000:
            out[-1] = out[-1] + " " + part
        else:
            out.append(part)
    return out


def extract(text: str) -> tuple:
    """Returns (largest percentage, [sentences]). A sentence is accepted if it has a customer, a percentage and sales."""
    found, best = [], None
    for s in sentences(text):
        s = s.strip()
        if len(s) > 450 or "%" not in s or not WHO.search(s) or not CONTEXT.search(s) or NOISE.search(s):
            continue
        pcts = [float(p) for p in PCT.findall(s) if 0 < float(p) <= 100]
        if not pcts:
            continue
        key = s[:120].lower()
        if any(key == f[:120].lower() for f in found):
            continue
        found.append(s)
        best = max(best or 0, max(pcts))
        if len(found) >= 6:
            break
    return best, found


def _scope(conn) -> list:
    rows = conn.execute(
        """
        SELECT cik FROM signals WHERE status IN ('waiting', 'open')
        UNION SELECT cik FROM watchlist
        UNION SELECT cik FROM track_screen WHERE track = 'X' AND passed = 1
        """).fetchall()
    return [r[0] for r in rows if r[0]]


def collect(limit: int = 60):
    today = dt.date.today().isoformat()
    with db() as conn:
        todo = []
        for cik in _scope(conn):
            f = conn.execute(
                f"SELECT accession, form, filed, primary_doc FROM sub_filings WHERE cik = ? AND form IN "
                f"({','.join('?' * len(FORMS))}) AND primary_doc IS NOT NULL ORDER BY filed DESC LIMIT 1",
                (cik, *FORMS)).fetchone()
            if not f:
                continue
            have = conn.execute("SELECT accession FROM customer_notes WHERE cik = ?", (cik,)).fetchone()
            if have and have[0] == f["accession"]:
                continue
            todo.append((cik, dict(f)))
    saved = 0
    for cik, f in todo[:limit]:
        try:
            raw = get(DOC_URL.format(cik=cik, acc=f["accession"].replace("-", ""), doc=f["primary_doc"]),
                      max_bytes=60_000_000, timeout=120)
        except FetchError:
            continue
        best, sents = extract(html_to_text((raw or b"").decode("utf-8", errors="replace")))
        with db() as conn:
            conn.execute("INSERT OR REPLACE INTO customer_notes (cik, accession, form, filed, max_pct, sentences, "
                         "fetched) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (cik, f["accession"], f["form"], f["filed"], best, json.dumps(sents, ensure_ascii=False),
                          today))
        saved += 1
    return saved, f"{saved} reports read, {max(0, len(todo) - limit)} in queue"
