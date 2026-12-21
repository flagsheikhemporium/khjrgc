# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""SEC text search (EDGAR full-text search): warning signs that do not show in the figures.

going_concern          auditor's or management's doubt about the company's survival (10-K, 10-Q)
atm                    continuous share sales into the market (at-the-market offering)
reverse_split          reverse split completed (8-K)
reverse_split_proposal reverse split proposed to shareholders (proxy statement)
"""

import datetime as dt
import time
from urllib.parse import urlencode

from ..db import db
from ..fetch import get_json

SEARCH_URL = "https://efts.sec.gov/LATEST/search-index?"
WINDOW_DAYS = 7
PAGE = 100
MAX_RESULTS = 10_000  # upper limit of SEC search for one query

QUERIES = {
    "going_concern": {"q": '"substantial doubt" "going concern"', "forms": "10-K,10-Q,10-K/A,10-Q/A"},
    "atm_1": {"q": '"at-the-market offering"', "forms": "424B5,424B3,8-K,S-3,10-Q,10-K"},
    "atm_2": {"q": '"at the market offering"', "forms": "424B5,424B3,8-K,S-3,10-Q,10-K"},
    "reverse_split": {"q": '"reverse stock split"', "forms": "8-K,DEF 14A,PRE 14A,DEF 14C,PRE 14C"},
}


def _flag_for(query: str, form: str) -> str:
    if query.startswith("atm"):
        return "atm"
    if query == "reverse_split":
        return "reverse_split" if form.startswith("8-K") else "reverse_split_proposal"
    return query


def _search_window(query: str, start: dt.date, end: dt.date) -> int:
    spec = QUERIES[query]
    rows = []
    offset = 0
    total = None
    while True:
        params = {"q": spec["q"], "forms": spec["forms"], "dateRange": "custom",
                  "startdt": start.isoformat(), "enddt": end.isoformat(), "from": offset}
        data = get_json(SEARCH_URL + urlencode(params)) or {}
        hits = data.get("hits", {})
        if total is None:
            total = int((hits.get("total") or {}).get("value") or 0)
        page = hits.get("hits") or []
        for h in page:
            src = h.get("_source") or {}
            accession = src.get("adsh") or (h.get("_id") or "").split(":")[0]
            form = src.get("form") or src.get("file_type") or ""
            filed = src.get("file_date") or ""
            if not accession or not filed:
                continue
            flag = _flag_for(query, form)
            for cik in src.get("ciks") or []:
                if str(cik).isdigit():
                    rows.append((accession, flag, int(cik), form, filed))
        offset += PAGE
        if not page or offset >= total or offset >= MAX_RESULTS:
            break
    with db() as conn:
        conn.execute("BEGIN")
        conn.executemany(
            "INSERT OR IGNORE INTO text_flags (accession, flag, cik, form, filed) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.execute(
            "INSERT INTO search_windows (query, start, end, hits, fetched) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(query, start) DO UPDATE SET end = excluded.end, hits = excluded.hits, fetched = excluded.fetched",
            (query, start.isoformat(), end.isoformat(), total or 0, int(time.time())),
        )
        conn.execute("COMMIT")
    return len(rows)


def collect(days_back: int = 14):
    today = dt.date.today()
    first = today - dt.timedelta(days=days_back)
    # Windows always start on a Monday so that daily and history runs use the same windows
    first -= dt.timedelta(days=first.weekday())
    with db() as conn:
        done = {(r["query"], r["start"]) for r in conn.execute(
            "SELECT query, start FROM search_windows WHERE end < ?",
            ((today - dt.timedelta(days=3)).isoformat(),),
        )}
    total = windows = 0
    start = first
    while start <= today:
        end = start + dt.timedelta(days=WINDOW_DAYS - 1)
        for query in QUERIES:
            if (query, start.isoformat()) in done:
                continue
            total += _search_window(query, start, min(end, today))
            windows += 1
        start += dt.timedelta(days=WINDOW_DAYS)
        if windows and windows % 40 == 0:
            print(f"  ... {windows} search windows, {total} hits", flush=True)
    return total, f"{windows} search windows ({len(QUERIES)} queries × week)"
