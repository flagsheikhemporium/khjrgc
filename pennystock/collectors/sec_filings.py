# free signals: https://194-242-56-10.sslip.io/m/gh
"""SEC EDGAR: daily filing index (all filings, all companies)."""

import datetime as dt
import time

from ..db import db
from ..fetch import FetchError, get_json, get_text

MASTER_URL = "https://www.sec.gov/Archives/edgar/daily-index/{y}/QTR{q}/master.{ymd}.idx"
# Directory listing of the quarter: tells which days have an index.
# SEC answers 403 for a missing file, so holidays cannot be inferred from the error code.
QUARTER_INDEX_URL = "https://www.sec.gov/Archives/edgar/daily-index/{y}/QTR{q}/index.json"


def _quarter(day: dt.date) -> int:
    return (day.month - 1) // 3 + 1


def _available_files(day: dt.date, cache: dict) -> set:
    key = (day.year, _quarter(day))
    if key not in cache:
        data = get_json(QUARTER_INDEX_URL.format(y=day.year, q=key[1]))
        items = (data or {}).get("directory", {}).get("item", [])
        cache[key] = {item.get("name", "") for item in items}
    return cache[key]


def _parse_master(text: str) -> list:
    lines = text.splitlines()
    start = 0
    for i, line in enumerate(lines):
        if line.startswith("-----"):
            start = i + 1
            break
    rows = []
    for line in lines[start:]:
        parts = line.split("|")
        if len(parts) != 5:
            continue
        cik, company, form, filed, path = (p.strip() for p in parts)
        if not cik.isdigit() or not path:
            continue
        if len(filed) == 8 and filed.isdigit():
            filed = f"{filed[:4]}-{filed[4:6]}-{filed[6:]}"
        accession = path.rsplit("/", 1)[-1].removesuffix(".txt")
        rows.append((int(cik), company, form, filed, path, accession))
    return rows


def collect_day(day: dt.date) -> int:
    url = MASTER_URL.format(y=day.year, q=_quarter(day), ymd=day.strftime("%Y%m%d"))
    text = get_text(url, encoding="latin-1")
    if text is None:
        return -1  # no file: weekend, holiday or not published yet
    rows = _parse_master(text)
    with db() as conn:
        conn.execute("BEGIN")
        before = conn.execute("SELECT COUNT(*) FROM filings").fetchone()[0]
        conn.executemany(
            "INSERT OR IGNORE INTO filings (accession, form, filed, path) VALUES (?, ?, ?, ?)",
            [(acc, form, filed, path) for _cik, _co, form, filed, path, acc in rows],
        )
        conn.executemany(
            "INSERT OR IGNORE INTO filing_parties (accession, cik, company) VALUES (?, ?, ?)",
            [(acc, cik, company) for cik, company, _f, _d, _p, acc in rows],
        )
        after = conn.execute("SELECT COUNT(*) FROM filings").fetchone()[0]
        conn.execute(
            "INSERT INTO index_days (day, rows, fetched_at) VALUES (?, ?, ?) "
            "ON CONFLICT(day) DO UPDATE SET rows = excluded.rows, fetched_at = excluded.fetched_at",
            (day.isoformat(), len(rows), int(time.time())),
        )
        conn.execute("COMMIT")
    return after - before


def collect(days_back: int = 7):
    today = dt.date.today()
    with db() as conn:
        done = {r[0] for r in conn.execute("SELECT day FROM index_days WHERE rows > 0")}
    new_total = days = skipped = 0
    errors = []
    listing: dict = {}
    for i in range(days_back, -1, -1):
        day = today - dt.timedelta(days=i)
        if day.weekday() >= 5:
            continue
        # The two latest days are always fetched again, because an index may be completed later
        if day.isoformat() in done and i > 1:
            continue
        try:
            if f"master.{day.strftime('%Y%m%d')}.idx" not in _available_files(day, listing):
                skipped += 1  # holiday or the index has not been published yet
                continue
            added = collect_day(day)
        except FetchError as e:
            errors.append(f"{day.isoformat()}: {e}")
            if len(errors) >= 5 and days == 0:
                raise FetchError("; ".join(errors[:3])) from None
            continue
        if added >= 0:
            new_total += added
            days += 1
        if days and days % 50 == 0:
            print(f"  ... {days} days processed, {new_total} new filings", flush=True)
    message = f"index of {days} days processed, {skipped} skipped (holiday/not published)"
    if errors:
        message += f", {len(errors)} errors: {errors[0]}"
        if days == 0:
            raise FetchError(message)
    return new_total, message
