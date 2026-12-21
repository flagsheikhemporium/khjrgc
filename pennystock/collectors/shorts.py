"""Short interest from FINRA: free, no API key, updated twice a month.

Settlement dates are in the middle and at the end of the month, and the data is published about a week
later. The latest date not yet stored is fetched, and only common stocks are kept.
EXTRA INFORMATION, does not affect signals.
"""

import csv
import datetime as dt
import io
import json

from ..db import db
from ..fetch import get

URL = "https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest"
# Generic identifier: the user's details (the email given to the SEC) are not sent to FINRA
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; research-client)", "Content-Type": "application/json",
           "Accept": "text/plain"}
PAGE = 5000
KEEP_DAYS = 800


def _post(body: dict) -> str:
    data = get(URL, headers=HEADERS, data=json.dumps(body).encode(), max_bytes=40_000_000, timeout=120)
    return (data or b"").decode("utf-8", errors="replace")


def parse_csv(text: str) -> list:
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        t = (r.get("symbolCode") or "").strip()
        if not t:
            continue

        def num(k):
            try:
                return float(r.get(k) or "")
            except ValueError:
                return None
        rows.append((t, (r.get("settlementDate") or "")[:10], num("currentShortPositionQuantity"),
                     num("previousShortPositionQuantity"), num("averageDailyVolumeQuantity"),
                     num("daysToCoverQuantity")))
    return rows


def _date_rows(day: str) -> list:
    out, offset = [], 0
    while True:
        text = _post({"limit": PAGE, "offset": offset,
                      "compareFilters": [{"compareType": "EQUAL", "fieldName": "settlementDate", "fieldValue": day}]})
        part = parse_csv(text) if text.strip() else []
        out += part
        if len(part) < PAGE:
            return out
        offset += PAGE


def collect():
    today = dt.date.today()
    with db() as conn:
        have = {r[0] for r in conn.execute("SELECT DISTINCT settle_date FROM short_interest")}
        common = {r[0] for r in conn.execute("SELECT ticker FROM securities WHERE is_common = 1")}
    saved, days = 0, []
    # Settlement dates are weekdays around the 15th and the last day of the month: try 40 days back
    for back in range(5, 45):
        d = today - dt.timedelta(days=back)
        if d.weekday() >= 5 or d.isoformat() in have:
            continue
        if not (10 <= d.day <= 16 or d.day >= 25):
            continue
        probe = _post({"limit": 1, "offset": 0, "compareFilters": [
            {"compareType": "EQUAL", "fieldName": "settlementDate", "fieldValue": d.isoformat()}]})
        if not probe.strip() or len(probe.strip().splitlines()) < 2:
            continue
        rows = [r for r in _date_rows(d.isoformat()) if r[0] in common]
        with db() as conn:
            conn.execute("BEGIN")
            conn.executemany("INSERT OR REPLACE INTO short_interest (ticker, settle_date, short_qty, prev_qty, "
                             "avg_volume, days_cover) VALUES (?, ?, ?, ?, ?, ?)", rows)
            conn.execute("DELETE FROM short_interest WHERE settle_date < ?",
                         ((today - dt.timedelta(days=KEEP_DAYS)).isoformat(),))
            conn.execute("COMMIT")
        saved += len(rows)
        days.append(d.isoformat())
    return saved, (f"{saved} rows, settlement dates {', '.join(days)}" if days else "no new settlement dates")
