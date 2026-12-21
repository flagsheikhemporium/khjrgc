# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Daily prices of the whole US stock market: Massive (formerly Polygon.io), free tier.

One call = one day of the whole market. Includes stocks that were delisted
later, so the history does not suffer from survivorship bias.
"""

import datetime as dt
import time

from .. import config
from ..db import db
from ..fetch import FetchError, get_json

GROUPED_URL = "https://api.massive.com/v2/aggs/grouped/locale/us/market/stocks/{day}?adjusted=true"


def _headers() -> dict:
    if not config.MASSIVE_API_KEY:
        raise FetchError("PENNYSTOCK_MASSIVE_API_KEY is missing from the settings file (pennystock.env)")
    return {"Authorization": f"Bearer {config.MASSIVE_API_KEY}"}


def fetch_day(day: dt.date) -> int:
    data = get_json(GROUPED_URL.format(day=day.isoformat()), headers=_headers())
    if data is None:
        return 0
    status = str(data.get("status", "")).upper()
    if status not in ("OK", "DELAYED"):
        raise FetchError(f"Massive responded: {status} {data.get('message', '')}"[:300])
    results = data.get("results") or []
    rows = []
    for r in results:
        ticker = r.get("T")
        if not ticker or r.get("c") is None:
            continue
        rows.append((ticker, day.isoformat(), r.get("o"), r.get("h"), r.get("l"), r.get("c"),
                     r.get("v"), r.get("vw"), r.get("n")))
    with db() as conn:
        conn.execute("BEGIN")
        conn.executemany(
            "INSERT OR REPLACE INTO prices_daily (ticker, date, o, h, l, c, v, vw, n) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        # A day is marked as done if data arrived or the day is clearly in the past (a holiday)
        if rows or day < dt.date.today() - dt.timedelta(days=4):
            conn.execute(
                "INSERT INTO price_days (day, rows, fetched_at) VALUES (?, ?, ?) "
                "ON CONFLICT(day) DO UPDATE SET rows = excluded.rows, fetched_at = excluded.fetched_at",
                (day.isoformat(), len(rows), int(time.time())),
            )
        conn.execute("COMMIT")
    return len(rows)


def update_last_close() -> None:
    with db() as conn:
        conn.execute(
            """
            UPDATE securities SET
              last_close = (SELECT p.c FROM prices_daily p WHERE p.ticker = securities.ticker
                            ORDER BY p.date DESC LIMIT 1),
              last_close_date = (SELECT p.date FROM prices_daily p WHERE p.ticker = securities.ticker
                                 ORDER BY p.date DESC LIMIT 1)
            """
        )


def collect(days_back: int = 7):
    today = dt.date.today()
    oldest_allowed = today - dt.timedelta(days=2 * 365 - 5)  # history limit of the free tier
    with db() as conn:
        done = {r[0] for r in conn.execute("SELECT day FROM price_days")}
    total = days = 0
    errors = []
    # Finished days only: during the morning run (06 UTC) the US day has not started yet, and the free
    # tier answers 403 for the current day. That is why today is always left out.
    for i in range(days_back, 0, -1):
        day = today - dt.timedelta(days=i)
        if day.weekday() >= 5 or day < oldest_allowed or day.isoformat() in done:
            continue
        try:
            total += fetch_day(day)
            days += 1
        except FetchError as e:
            errors.append(f"{day.isoformat()}: {e}"[:200])
        if days and days % 20 == 0:
            print(f"  ... {days} days fetched, {total} price rows", flush=True)
    update_last_close()
    if errors and not days:
        # Every fetch failed: a real problem (e.g. the key), shown as an error in the report
        raise FetchError("; ".join(errors[:3]))
    note = f" · {len(errors)} days could not be fetched: {errors[0]}" if errors else ""
    return total, f"{days} trading days fetched{note}"
