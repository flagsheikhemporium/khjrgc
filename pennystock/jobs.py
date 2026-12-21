# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Collector runs: the daily run and the history backfill."""

import os
import shutil
import time

from . import config, metrics, mood, notify, quality, signals, tracks
from .collectors import (base, companies, customers, form4, ownership, prices, profiles, sec_filings, shorts,
                         textsearch, universe, warrants)
from .db import db


def daily() -> bool:
    started = int(time.time())
    results = [
        base.run("universe", universe.collect),
        base.run("prices", prices.collect, 7),
        base.run("sec-filings", sec_filings.collect, 7),
        base.run("form4", form4.collect, 5000),
        base.run("companies", companies.collect),
        base.run("text-flags", textsearch.collect, 14),
        base.run("metrics", metrics.compute),
        base.run("signals", tracks.run_daily),
        base.run("signals-track", signals.track_daily),
        base.run("quality", quality.report),
        base.run("mood", mood.compute),   # fear & greed: website only, never in signals or notifications
        # Extra information for the company page (does not affect signals)
        base.run("ownership", ownership.collect, 3000),
        base.run("shorts", shorts.collect),
        base.run("customers", customers.collect, 60),
        base.run("warrants", warrants.collect, 60),
        # The AI analysis runs on its own timer (pennystock-ai.timer) right after Google resets
        # the daily quota at midnight in California. The morning run would hit the end of the previous quota day.
        base.run("calendar", _weekly_calendar),
        base.run("profiles", profiles.collect, 30),
    ]
    notify.collection_report("daily", started)
    return all(results)


def _weekly_calendar():
    """On Mondays, sends upcoming report dates (open signals and watchlist) as a notification."""
    import datetime as dt
    from . import intel
    if dt.date.today().weekday() != 0:
        return 0, "not Monday"
    intel.weekly_digest()
    return 1, "weekly calendar sent"


def backfill(days: int) -> bool:
    started = int(time.time())
    results = [
        base.run("universe", universe.collect),
        base.run("prices-backfill", prices.collect, days),
        base.run("sec-filings-backfill", sec_filings.collect, days),
        base.run("form4-backfill", form4.collect, 10**9),
        base.run("companies-backfill", companies.collect),
        base.run("text-flags-backfill", textsearch.collect, days),
        base.run("metrics", metrics.compute),
    ]
    notify.collection_report("backfill", started)
    return all(results)


def status() -> dict:
    with db() as conn:
        runs = conn.execute(
            """
            SELECT r.name, r.started, r.finished, r.ok, r.rows, r.message
            FROM collector_runs r
            JOIN (SELECT name, MAX(id) AS id FROM collector_runs GROUP BY name) last ON last.id = r.id
            ORDER BY r.name
            """
        ).fetchall()
        counts = {
            "Stocks (active)": conn.execute("SELECT COUNT(*) FROM securities WHERE active = 1").fetchone()[0],
            "Common stocks": conn.execute(
                "SELECT COUNT(*) FROM securities WHERE active = 1 AND is_common = 1").fetchone()[0],
            f"Tracked (under ${config.SCOPE_MAX_PRICE:g})": conn.execute(
                "SELECT COUNT(*) FROM securities WHERE active = 1 AND is_common = 1 "
                "AND last_close IS NOT NULL AND last_close < ?", (config.SCOPE_MAX_PRICE,)).fetchone()[0],
            "Price days": conn.execute("SELECT COUNT(*) FROM price_days WHERE rows > 0").fetchone()[0],
            "Price rows": conn.execute("SELECT COALESCE(SUM(rows), 0) FROM price_days").fetchone()[0],
            "Latest price day": conn.execute("SELECT MAX(day) FROM price_days WHERE rows > 0").fetchone()[0],
            "SEC filings": conn.execute("SELECT COUNT(*) FROM filings").fetchone()[0],
            "Latest SEC day": conn.execute("SELECT MAX(day) FROM index_days WHERE rows > 0").fetchone()[0],
            "Form 4 in queue (all companies)": conn.execute(
                "SELECT COUNT(*) FROM filings WHERE form IN ('4', '4/A') AND parsed = 0").fetchone()[0],
            "Insider trades": conn.execute("SELECT COUNT(*) FROM insider_trades").fetchone()[0],
            "Open-market insider buys (P)": conn.execute(
                "SELECT COUNT(*) FROM insider_trades WHERE tx_code = 'P'").fetchone()[0],
            "Companies with financial data": conn.execute(
                "SELECT COUNT(*) FROM company_info WHERE facts_fetched IS NOT NULL").fetchone()[0],
            "Financial figures": conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0],
            "Text search hits (risks)": conn.execute("SELECT COUNT(*) FROM text_flags").fetchone()[0],
            "Tracked without red flags": conn.execute(
                "SELECT COUNT(*) FROM company_metrics WHERE active = 1 AND red_flags = 0 "
                "AND last_close < ?", (config.SCOPE_MAX_PRICE,)).fetchone()[0],
        }
    db_bytes = sum(
        os.path.getsize(p) for p in (str(config.DB_PATH), str(config.DB_PATH) + "-wal")
        if os.path.exists(p)
    )
    disk = shutil.disk_usage(config.DATA_DIR)
    return {
        "runs": [dict(r) for r in runs],
        "counts": counts,
        "db_mb": round(db_bytes / 1e6, 1),
        "disk_free_gb": round(disk.free / 1e9, 1),
        "disk_used_pct": round(100 * (disk.total - disk.free) / disk.total, 1),
    }
