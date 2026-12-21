"""Fills an EMPTY database with invented companies, for screenshots and for developing the pages.

Nothing here is real: the companies, prices, people and returns are made up, and the price paths are chosen so that
every state of a signal can be seen. They say nothing about how the Tenbagger Screen performs.

Usage (docs/LOCAL.md explains the settings):
    PENNYSTOCK_DATA_DIR=$PWD/demo PENNYSTOCK_ENV_FILE=/dev/null PENNYSTOCK_COOKIE_SECURE=0 python tools/demo_data.py
"""

import datetime as dt
import math
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pennystock import config, metrics, mood, signals, tracks  # noqa: E402
from pennystock.db import db, init_db  # noqa: E402

random.seed(7)
TODAY = dt.date.today()
DAYS = [d for d in (TODAY - dt.timedelta(days=n) for n in range(720, 0, -1)) if d.weekday() < 5]
NOW = int(time.time())

# ticker, name, industry, price at signal time, P/B, FCF yield, days since signal, price multiple since then
COMPANIES = [
    ("DMOA", "Demo Harbor Logistics", "Trucking (No Local)", 2.10, 0.41, 0.22, 335, 1.5),
    ("DMOB", "Demo Prairie Foods", "Food and Kindred Products", 1.35, 0.46, 0.31, 320, 2.4),
    ("DMOC", "Demo Northlight Media", "Radio Broadcasting Stations", 0.82, 0.33, 0.28, 270, 0.6),
    ("DMOD", "Demo Ridge Apparel", "Apparel and Other Finished Products", 3.40, 0.72, 0.14, 210, 1.2),
    ("DMOE", "Demo Cedar Components", "Electronic Components", 2.75, 0.64, 0.12, 150, 0.9),
    ("DMOF", "Demo Lakeside Printing", "Commercial Printing", 1.90, 0.88, 0.16, 90, 1.1),
    ("DMOG", "Demo Summit Tools", "Metalworking Machinery", 4.20, 0.47, 0.18, 4, 1.0),
    ("DMOH", "Demo Delta Packaging", "Plastics Products", 2.55, 0.81, 0.11, 4, 1.0),
]


def walk(start, end, n, vol, seed):
    """A noisy path from start to end."""
    r = random.Random(seed)
    noise = [0.0]
    for _ in range(n - 1):
        noise.append(noise[-1] + r.gauss(0, vol))
    return [start * (end / start) ** (i / max(1, n - 1)) * math.exp(noise[i] - noise[-1] * i / max(1, n - 1))
            for i in range(n)]


def add_prices(conn, ticker, closes, shares_a_day, seed):
    r, prev = random.Random(seed), closes[0]
    for day, c in zip(DAYS, closes):
        o = prev * (1 + r.gauss(0, 0.006))
        hi, lo = max(o, c) * (1 + abs(r.gauss(0, 0.010))), min(o, c) * (1 - abs(r.gauss(0, 0.010)))
        conn.execute("INSERT INTO prices_daily VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (ticker, day.isoformat(), o, hi, lo, c, shares_a_day * r.uniform(0.6, 1.6), (hi + lo + c) / 3, 900))
        prev = c


def add_security(conn, ticker, name, cik, last, etf=0):
    conn.execute("INSERT INTO securities (ticker, name, exchange, is_etf, is_common, cik, active, first_seen, last_seen, "
                 "last_close, last_close_date) VALUES (?, ?, 'Nasdaq', ?, ?, ?, 1, ?, ?, ?, ?)",
                 (ticker, name, etf, 1 - etf, cik, NOW, NOW, last, DAYS[-1].isoformat()))


def add_facts(conn, cik, price, pb, fcf_yield):
    """Five fiscal years and the quarters of the last two, so that 12-month figures can be calculated."""
    shares = 42e6
    mcap = price * shares
    equity, fcf = mcap / pb, mcap * fcf_yield
    q_ends = []
    y, q = TODAY.year - 5, 1
    while True:
        end = dt.date(y, q * 3, {1: 31, 2: 30, 3: 30, 4: 31}[q])
        if end + dt.timedelta(days=42) >= TODAY:
            break
        q_ends.append((y, q, end))
        y, q = (y + 1, 1) if q == 4 else (y, q + 1)

    def put(concept, start, end, val, form, filed):
        conn.execute("INSERT INTO facts (cik, concept, tag, start, end, val, form, fp, filed, accn) "
                     "VALUES (?, ?, 'demo', ?, ?, ?, ?, '', ?, ?)",
                     (cik, concept, start, end.isoformat(), val, form, filed.isoformat(), f"demo-{cik}-{end}"))

    for y, q, end in q_ends:
        g = 1 + 0.05 * (y - TODAY.year + 1) + 0.01 * q
        form = "10-K" if q == 4 else "10-Q"
        filed = end + dt.timedelta(days=40)
        start = dt.date(y, 1, 1).isoformat()
        part = q / 4
        revenue = mcap * 2.4 * g
        for concept, val in (("revenue", revenue), ("gross_profit", revenue * 0.31), ("op_income", revenue * 0.06),
                             ("net_income", revenue * 0.04), ("op_cf", fcf * 1.4 * g), ("capex", fcf * 0.4 * g)):
            put(concept, start, end, val * part, form, filed)
        for concept, val in (("assets", equity * 1.7), ("liabilities", equity * 0.7), ("equity", equity),
                             ("assets_current", equity * 0.8), ("liabilities_current", equity * 0.4),
                             ("cash", equity * 0.25), ("long_term_debt", equity * 0.2), ("retained_earnings", equity * 0.3),
                             ("shares_dei", shares * (1 + 0.01 * (y - TODAY.year)))):
            put(concept, None, end, val, form, filed)
        conn.execute("INSERT INTO sub_filings (accession, cik, form, filed, report_date) VALUES (?, ?, ?, ?, ?)",
                     (f"demo-{cik}-{end}", cik, form, filed.isoformat(), end.isoformat()))


def run_as_of(day):
    """Runs the real signal code as if today were the given day."""
    class FakeDate(dt.date):
        @classmethod
        def today(cls):
            return cls(day.year, day.month, day.day)

    class FakeModule:
        date, datetime, timedelta, timezone = FakeDate, dt.datetime, dt.timedelta, dt.timezone

    with db() as conn:
        conn.execute("DELETE FROM price_days")
        # Each demo company joins the list on its own signal day
        for k, c in enumerate(COMPANIES):
            conn.execute("UPDATE securities SET active = ? WHERE cik = ?",
                         (int(TODAY - dt.timedelta(days=c[6]) <= day), 9_900_001 + k))
        conn.executemany("INSERT INTO price_days VALUES (?, 5000, ?)", [(d.isoformat(), NOW) for d in DAYS if d < day])
    real, tracks.dt = tracks.dt, FakeModule
    try:
        print(day, tracks.run_daily()[1])
    finally:
        tracks.dt = real


def main():
    init_db()
    with db() as conn:
        if conn.execute("SELECT COUNT(*) FROM securities").fetchone()[0]:
            sys.exit(f"The database in {config.DATA_DIR} is not empty. Demo data goes only into an empty one.")
        conn.execute("BEGIN")
        for k, (tk, name, industry, price, pb, fy, ago, mult) in enumerate(COMPANIES):
            cik = 9_900_001 + k
            before = sum(1 for d in DAYS if d < TODAY - dt.timedelta(days=ago))
            after = len(DAYS) - before
            closes = walk(price * 2.1, price, before, 0.022, k)
            # Flat before the signal, so that the price is near its 12-month low on the signal day
            closes = [max(c, price * 0.97) for c in closes] + walk(price, price * mult, after + 1, 0.020, 50 + k)[1:]
            add_prices(conn, tk, closes, 900_000 / price, k)
            add_security(conn, tk, name + " Inc. (invented)", cik, closes[-1])
            conn.execute("INSERT INTO company_info (cik, name, sic, sic_desc, state, fiscal_year_end, tickers, exchanges, "
                         "subs_fetched, facts_fetched) VALUES (?, ?, '3000', ?, 'DE', '1231', ?, 'Nasdaq', ?, ?)",
                         (cik, name + " Inc. (invented)", industry, tk, TODAY.isoformat(), TODAY.isoformat()))
            conn.execute("INSERT INTO company_profile (cik, ticker, description, fetched) VALUES (?, ?, ?, ?)",
                         (cik, tk, f"{name} is an invented company used to demonstrate the pages of Pennystock Tool.",
                          TODAY.isoformat()))
            add_facts(conn, cik, price, pb, fy)
            if k in (0, 4, 6):
                for s in range(2):
                    filed = (TODAY - dt.timedelta(days=ago + 12 + 9 * s)).isoformat()
                    conn.execute("INSERT INTO insider_trades (accession, seq, issuer_cik, owner_cik, owner_name, is_officer, "
                                 "is_director, officer_title, security_title, tx_date, tx_code, shares, price, acq_disp, "
                                 "shares_after, filed) VALUES (?, 0, ?, ?, ?, ?, ?, ?, 'Common Stock', ?, 'P', ?, ?, 'A', ?, ?)",
                                 (f"demo-ins-{k}-{s}", cik, 8_800_000 + s, ("Example Person One", "Example Person Two")[s],
                                  1 - s, s, "CEO" if s == 0 else None, filed, 20_000 * (s + 1), price, 250_000, filed))
        for k in range(300):   # background market: enough stocks for the benchmark and the mood gauge
            start = random.uniform(0.6, 4.2) if k < 260 else random.uniform(10, 90)
            closes = walk(start, start * random.uniform(0.45, 1.5), len(DAYS), 0.02, 200 + k)
            add_prices(conn, f"BG{k:03d}", closes, 400_000, 200 + k)
            add_security(conn, f"BG{k:03d}", f"Background Stock {k} (invented)", 9_910_000 + k, closes[-1])
        for j, (etf, end) in enumerate((("SPY", 1.22), ("IWM", 1.10), ("HYG", 1.04), ("IEF", 1.01), ("TLT", 0.97))):
            base = (560, 220, 78, 94, 90)[j]
            closes = walk(base, base * end, len(DAYS), 0.007, 400 + j)
            add_prices(conn, etf, closes, 5_000_000, 400 + j)
            add_security(conn, etf, f"{etf} (invented prices)", None, closes[-1], etf=1)
        conn.execute("COMMIT")
    for day in sorted({TODAY - dt.timedelta(days=c[6]) for c in COMPANIES} | {TODAY}):
        run_as_of(day)
    print(metrics.compute())
    print(signals.track_daily()[1])
    print(mood.compute())


if __name__ == "__main__":
    main()
