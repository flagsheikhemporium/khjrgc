"""Page queries: signals, company page analyses and charts."""

import datetime as dt
import json
import statistics

from . import fmt
from .db import db


SIGNAL_GROUPS = {"TOP": "⭐ Top", "BUY": "🟢 Buy", "X": "◎ Whole Tenbagger Screen"}


def _is_top(r) -> bool:
    pb = (json.loads(r["snapshot"]) or {}).get("ratio") if r.get("snapshot") else None
    return r.get("track") == "X" and pb is not None and pb < 0.5


def _iwm_ret(iwm, start, end):
    """Return of IWM (small-cap index) over the same period as the signal: a benchmark."""
    if iwm is None or not len(iwm) or not start or not end:
        return None
    i, j = iwm.index_on_or_before(start), iwm.index_on_or_before(end)
    if i is None or j is None or j < i:
        return None
    a = iwm.o[i] or iwm.c[i]
    return iwm.c[j] / a - 1 if a else None


def group_stats(rows: list) -> dict:
    """Situation today: open signals valued at the latest price, halves already sold included, costs deducted."""
    rets = [r["ret_net"] for r in rows if r.get("ret_net") is not None]
    iwm = [r["iwm_ret"] for r in rows if r.get("iwm_ret") is not None and r.get("ret_net") is not None]
    days = [r["days"] for r in rows if r.get("days") is not None]
    mean = statistics.fmean(rets) if rets else None
    iwm_mean = statistics.fmean(iwm) if iwm else None
    # Penny stock benchmark (bench.py): the same costs are deducted as from the signal, so the comparison is fair
    pairs = [(r["ret_net"], (1 + r["bench_med"]) * (1 - (r.get("cost") or 0.03)) - 1) for r in rows
             if r.get("ret_net") is not None and r.get("bench_med") is not None]
    p_mean = statistics.fmean(b for _a, b in pairs) if pairs else None
    p_sig = statistics.fmean(a for a, _b in pairs) if pairs else None
    return {
        "penny_mean": p_mean,
        "penny_median": statistics.median(b for _a, b in pairs) if pairs else None,
        "edge_penny": (p_sig - p_mean) if pairs else None,
        "beat_penny": (sum(1 for a, b in pairs if a > b) / len(pairs)) if pairs else None,
        "penny_n": len(pairs),
        "n": len(rows),
        "open": sum(1 for r in rows if r["status"] in ("waiting", "open")),
        "done": sum(1 for r in rows if r["status"] in ("closed", "invalidated")),
        "measured": len(rets),
        "doubled": sum(1 for r in rows if r.get("t1_hit")),
        "doubled_pct": (sum(1 for r in rows if r.get("t1_hit")) / len(rows)) if rows else None,
        "median": statistics.median(rets) if rets else None,
        "mean": mean,
        "win": (sum(1 for x in rets if x > 0) / len(rets)) if rets else None,
        "best": max(rets) if rets else None,
        "worst": min(rets) if rets else None,
        "max_gain": max((r["max_gain"] for r in rows if r.get("max_gain") is not None), default=None),
        "iwm_mean": iwm_mean,
        "edge": (mean - iwm_mean) if mean is not None and iwm_mean is not None else None,
        "days": statistics.fmean(days) if days else None,
    }


SIGNAL_PRICE = {"all": "All prices", "u1": "Under $1", "1to5": "$1–5"}
SIGNAL_REGIME = {"all": "All", "green": "🟢 Risk on", "neutral": "🟡 Neutral", "red": "🔴 Risk off"}
SIGNAL_EXTRA = {"all": "All", "clean": "No warnings", "insider": "👥 Insiders bought",
                "activist": "🦈 Activist (13D)"}


def watch_info(r: dict) -> dict:
    """Extra information followed per signal: use these to narrow down what to look at."""
    try:
        sn = json.loads(r["snapshot"]) if r.get("snapshot") else {}
    except (TypeError, ValueError):
        sn = {}
    m = sn.get("metrics") or {}
    fcf, mcap = m.get("fcf_ttm"), m.get("market_cap")
    warns = [f.get("title") for f in sn.get("flags") or [] if f.get("severity") == "yellow"]
    warns += list(sn.get("notes") or [])
    return {
        "regime": r.get("regime") or sn.get("regime"),
        "pb": m.get("pb"),
        "fcf_yield": (fcf / mcap) if fcf and mcap else None,
        "mcap": mcap,
        "dilution": m.get("dilution_pct"),
        "growth": m.get("revenue_growth"),
        "band": "u1" if (r.get("ref_price") or 0) < 1 else "1to5",
        "insider": any("insiders bought" in (x.get("text") or "") for x in sn.get("reasons") or []),
        "activist": bool(sn.get("activists")),
        "warns": [w for w in warns if w],
    }


def _short_map(conn, rows: list) -> dict:
    """Latest short interest (FINRA) for signal companies: {cik: {"pct", "days", "date"}}.
    Share = sold short / share count. Extra information, does not affect the signal."""
    tickers = {r["ticker"]: r["cik"] for r in rows if r.get("ticker")}
    if not tickers:
        return {}
    marks = ",".join("?" * len(tickers))
    try:
        latest = conn.execute(
            f"""
            SELECT si.ticker, si.short_qty, si.days_cover, si.settle_date
            FROM short_interest si
            JOIN (SELECT ticker, MAX(settle_date) AS d FROM short_interest WHERE ticker IN ({marks}) GROUP BY ticker) l
              ON l.ticker = si.ticker AND l.d = si.settle_date
            """, list(tickers)).fetchall()
    except Exception:   # noqa: BLE001 - table missing in an old database: the column stays empty
        return {}
    ciks = sorted(set(tickers.values()))
    shares = {r[0]: r[1] for r in conn.execute(
        f"SELECT cik, shares FROM company_metrics WHERE cik IN ({','.join('?' * len(ciks))})", ciks)}
    out = {}
    for t, qty, days, date in latest:
        cik = tickers[t]
        sh = shares.get(cik)
        out[cik] = {"pct": (qty / sh * 100) if qty is not None and sh else None,
                    "days": days if days is not None and days < 900 else None, "date": date}
    return out


def signal_list(status: str = "all", track: str = "X", price: str = "all", regime: str = "all",
                extra: str = "all") -> dict:
    from .factors import load_prices
    with db() as conn:
        all_rows = [dict(r) for r in conn.execute(
            "SELECT * FROM signals WHERE status != 'archived' ORDER BY signal_date DESC, id DESC")]
        iwm = load_prices(conn, "IWM")
        shorts = _short_map(conn, all_rows)
    for r in all_rows:
        r["short"] = shorts.get(r["cik"])
    for r in all_rows:
        r["top"] = _is_top(r)
        r["tier"] = "TOP" if r["top"] else ("BUY" if r["track"] == "X" else r["track"])
        r["iwm_ret"] = _iwm_ret(iwm, r.get("entry_date"), r.get("exit_date") or r.get("last_date"))
        if r.get("entry_date") and (r.get("exit_date") or r.get("last_date")):
            r["days"] = (dt.date.fromisoformat((r.get("exit_date") or r["last_date"])[:10])
                         - dt.date.fromisoformat(r["entry_date"][:10])).days
        else:
            r["days"] = None
        r["w"] = watch_info(r)

    def keep(r):
        w = r["w"]
        if price != "all" and w["band"] != price:
            return False
        if regime != "all" and w["regime"] != regime:
            return False
        if extra == "clean" and w["warns"]:
            return False
        if extra == "insider" and not w["insider"]:
            return False
        if extra == "activist" and not w["activist"]:
            return False
        return True

    # The filters apply to both the list and the statistics: see how the chosen subset has performed
    all_rows = [r for r in all_rows if keep(r)]

    def in_track(r):
        if track == "all":
            return True
        if track in ("TOP", "BUY"):
            return r["tier"] == track
        return r["track"] == track

    sel = [r for r in all_rows if in_track(r)]
    rows = sel
    if status == "open":
        rows = [r for r in sel if r["status"] in ("waiting", "open")]
    elif status == "closed":
        rows = [r for r in sel if r["status"] in ("closed", "invalidated")]
    k10 = [r for r in all_rows if r["track"] == "X"]
    compare = {key: group_stats([r for r in k10 if key == "X" or r["tier"] == key]) for key in SIGNAL_GROUPS}
    st = group_stats(sel)
    return {
        "rows": rows,
        "stats": st,
        "compare": compare,
        "groups": SIGNAL_GROUPS,
        # old keys (overview and selftest)
        "total": st["n"], "open": st["open"], "closed": st["done"], "win_rate": st["win"],
        "median_closed": st["median"], "mean_all": st["mean"],
    }


def archive_list() -> list:
    """Signals archived in resets as a compact summary (one row per reset and group)."""
    with db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM signal_archive WHERE track = 'X' ORDER BY reset_date DESC, id")]
    out = {}
    for r in rows:
        g = out.setdefault(r["reset_date"], {"label": r["label"], "date": r["reset_date"], "TOP": [], "BUY": []})
        g["TOP" if r["tier"] == "TOP" else "BUY"].append(r)
    res = []
    for g in out.values():
        res.append({"label": g["label"], "date": g["date"],
                    "TOP": group_stats(g["TOP"]), "BUY": group_stats(g["BUY"]),
                    "X": group_stats(g["TOP"] + g["BUY"])})
    return res


class _NoContext:
    """Light stand-in for tracks.Context on the company page (does not load all insider and 13D data)."""

    def activists(self, *_a):
        return []

    def insider_buys(self, *_a):
        return 0


def company_now(cik: int) -> dict:
    """Company page Overview: the same analyses as in signals, but with today's data.
    Extra information, not a signal and does not affect signals."""
    from . import biz, metrics, risk, sec_bg, ta, tracks
    from .factors import load_prices
    today = dt.date.today()
    out = {"sec": None, "biz": None, "ta": None, "top": False, "mode": "now", "k10": None, "risk": None}
    with db() as conn:
        try:
            out["biz"] = biz.analyze(conn, cik)
        except Exception:   # noqa: BLE001 - the page works even if the analysis fails
            out["biz"] = {"years": [], "notes": [], "note": "The business analysis could not be calculated."}
        m = (out["biz"] or {}).get("metrics") or {}
        out["top"] = bool(m.get("pb") is not None and 0 < m["pb"] < 0.5)
        out["risk"] = risk.analyze(m, m.get("last_close")) if m else None
        out["sec"] = sec_bg.analyze(conn, cik, today.isoformat(), m)
        data = metrics.load_company(conn, cik)
        ticker = tracks.ticker_for(data)
        if ticker:
            ps = load_prices(conn, ticker)
            if len(ps):
                out["ta"] = ta.signal_ta(ps, ps.dates[-1], out["top"])
                try:
                    ev = tracks.evaluate_k10(conn, cik, today, data, ps, "neutral", _NoContext())
                    out["k10"] = {
                        "ok": [r["text"] for r in ev["reasons"] if r["text"].startswith("✓")],
                        "fail": [x for x in ev["rejections"]],
                        "signal": ev["signal"],
                    }
                except Exception:   # noqa: BLE001
                    out["k10"] = None
    return out


# Study 15 (25 years of QuantConnect data, screen as in Pennystock Tool): share of signals that
# reached the level. p2 = within 2 years (2000-09, 2010-20, 2021-23), p5 = within 5 years (2000-09, 2010-20),
# med = median time in months (same periods). Based on monthly closes, so slightly more often in reality.
LEVEL_PROB = {
    "TOP": {2: ((65.6, 52.0, 29.6), (75.3, 66.7), (7, 11, 9)), 4: ((34.0, 19.3, 7.0), (53.0, 31.3), (17, 20, 13)),
            8: ((8.5, 5.7, 0.0), (26.3, 12.0), (28, 26, None)), 16: ((2.4, 2.0, 0.0), (7.3, 3.7), (38, 22, None)),
            32: ((0.0, 0.7, 0.0), (2.0, 1.7), (45, 52, None))},
    "BUY": {2: ((42.9, 31.7, 15.3), (59.2, 50.0), (14, 18, 14)), 4: ((12.0, 6.7, 1.7), (26.9, 16.7), (28, 31, 22)),
             8: ((1.4, 1.0, 0.0), (7.3, 5.0), (42, 38, None)), 16: ((0.0, 0.0, 0.0), (1.9, 1.2), (48, 47, None)),
             32: ((0.0, 0.0, 0.0), (0.3, 0.0), (54, None, None))},
}


def _prob_text(tier: str, mult: int) -> str:
    p = LEVEL_PROB.get(tier, {}).get(mult)
    if not p:
        return ""
    p2, p5, med = p

    def f(x):
        return f"{x:.0f}" if x >= 1 or x == 0 else f"{x:.1f}"
    meds = [m for m in med if m]
    mtxt = (f" · typically {min(meds)}–{max(meds)} months" if len(set(meds)) > 1 else f" · typically {meds[0]} months") if meds else ""
    return (f"In testing reached within 2 years by {f(p2[0])} / {f(p2[1])} / {f(p2[2])}%, "
            f"within 5 years by {f(p5[0])} / {f(p5[1])}%{mtxt}")


def ladder_rows(r: dict) -> list:
    """All sell levels of rule E for the signal page: price, what to sell and when the level was reached."""
    if (r.get("exit_rule") or "") != "E":
        return []
    from .strategy import EXITS
    n = EXITS["E"].get("ladder_steps") or 5
    base = r.get("entry_price") or r.get("ref_price")
    hits = [e for e in r.get("events", []) if e["kind"] in ("double", "ladder_done")]
    tier = "TOP" if _is_top(r) else "BUY"
    rows = []
    for k in range(1, n + 1):
        left = 0.5 ** k
        hit = hits[k - 1] if len(hits) >= k else None
        rows.append({
            "step": k, "mult": 2 ** k, "price": base * 2 ** k if base else None,
            "action": "sell everything left, trade complete" if k == n
            else f"sell half of the remainder, {left * 100:g}% left",
            "date": hit["date"] if hit else None, "fill": hit["price"] if hit else None,
            "prob": _prob_text(tier, 2 ** k) if r.get("track") == "X" else "",
        })
    return rows


def company_signals(cik: int) -> list:
    from . import biz, risk, sec_bg, ta
    from .factors import load_prices
    prices = {}
    biz_info = None
    with db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM signals WHERE cik = ? ORDER BY signal_date DESC, id DESC", (cik,))]
        for r in rows:
            # Technical picture on the signal day: extra information, does not affect the signal
            if r["track"] == "X":
                if r["ticker"] not in prices:
                    prices[r["ticker"]] = load_prices(conn, r["ticker"])
                r["ta"] = ta.signal_ta(prices[r["ticker"]], r["signal_date"], _is_top(r))
            else:
                r["ta"] = None
            r["snap"] = json.loads(r["snapshot"])
            r["events"] = [dict(e) for e in conn.execute(
                "SELECT date, kind, price, text FROM signal_events WHERE signal_id = ? ORDER BY date, id", (r["id"],))]
            j = conn.execute("SELECT * FROM journal WHERE signal_id = ?", (r["id"],)).fetchone()
            r["journal"] = dict(j) if j else None
            r["ladder"] = ladder_rows(r)
            # SEC background: what the filings tell (extra information, does not affect the signal)
            r["sec"] = sec_bg.analyze(conn, cik, r["signal_date"], (r["snap"] or {}).get("metrics"))
            if biz_info is None:
                try:
                    biz_info = biz.analyze(conn, cik)
                except Exception:   # noqa: BLE001 - the page works even if the analysis fails
                    biz_info = {"years": [], "notes": [], "note": "The business analysis could not be calculated."}
            r["biz"] = biz_info
            bm = (biz_info or {}).get("metrics") or {}
            r["risk"] = risk.analyze(bm, bm.get("last_close")) if r["track"] == "X" and bm else None
    return rows


def clean_candles(ps) -> tuple:
    """Candles for the chart without broken rows. A single bad day (a missing value or
    e.g. a 100,000-fold high) ruins the scale of the whole chart, so they are repaired or dropped."""
    candles, volume, closes = [], [], []
    good = [c for c in ps.c if c and c > 0]
    if not good:
        return [], []
    first = statistics.median(good)
    for d, o, h, l, c, v in zip(ps.dates, ps.o, ps.h, ps.l, ps.c, ps.v):
        if not c or c <= 0:
            continue
        ref = statistics.median(closes[-20:]) if len(closes) >= 5 else first
        if ref > 0 and not (ref / 20 <= c <= ref * 20):
            continue      # close from another world entirely: data error
        o = o if o and ref / 20 <= o <= ref * 20 else c
        h = h if h and h >= max(o, c) and h <= max(o, c) * 5 else max(o, c)
        l = l if l and 0 < l <= min(o, c) and l >= min(o, c) / 5 else min(o, c)
        closes.append(c)
        candles.append({"time": d, "open": o, "high": h, "low": l, "close": c})
        volume.append({"time": d, "value": v if v and v > 0 else 0})
    return candles, volume


def chart_data(cik: int, signal_id=None) -> dict:
    """Chart data: candles, volume, markers (signals, insider buys, important filings) and level lines."""
    from .factors import load_prices
    from .metrics import load_company
    empty = {"ticker": None, "candles": [], "volume": [], "markers": [], "lines": []}
    with db() as conn:
        data = load_company(conn, cik)
        sigs = [dict(r) for r in conn.execute("SELECT * FROM signals WHERE cik = ? ORDER BY signal_date", (cik,))]
        ticker = next((s["ticker"] for s in sigs if s["id"] == signal_id), None) if signal_id else None
        if not ticker:
            sec = data.get("sec") or {}
            ticker = sec.get("ticker") or data.get("last_ticker")
        if not ticker:
            return empty
        ps = load_prices(conn, ticker)
        buys = conn.execute(
            "SELECT tx_date, SUM(shares * price) AS value FROM insider_trades "
            "WHERE issuer_cik = ? AND tx_code = 'P' AND price > 0 AND tx_date IS NOT NULL AND price < 1000 AND shares * price < 50000000 GROUP BY tx_date",
            (cik,)).fetchall()
        events = [dict(r) for r in conn.execute(
            "SELECT date, kind, price FROM signal_events WHERE signal_id = ? ORDER BY date", (signal_id,))] \
            if signal_id else []
    if not len(ps):
        return {**empty, "ticker": ticker}

    def snap(d):
        i = ps.index_on_or_before(d)
        return ps.dates[i] if i is not None else None

    candles, volume = clean_candles(ps)
    markers = []
    for b in buys:
        t = snap(b["tx_date"])
        if t:
            markers.append({"time": t, "position": "belowBar", "color": "#16a34a", "shape": "arrowUp",
                            "text": "Insider " + fmt.usd(b['value'] or 0)})
    important = ("3.01", "3.02", "4.01", "4.02", "1.03")
    for f in data["filings"]:
        items = [i for i in (f.get("items") or "").split(",") if i]
        hit = [i for i in items if i in important]
        if f["form"] in ("S-1", "S-3", "F-1", "F-3", "424B4", "424B5") or hit:
            t = snap(f["filed"])
            if t:
                markers.append({"time": t, "position": "aboveBar", "color": "#dc2626", "shape": "circle",
                                "text": f["form"] + (" " + ",".join(hit) if hit else "")})
    for s in sigs:
        t = snap(s["signal_date"])
        if t:
            markers.append({"time": t, "position": "belowBar",
                            "color": "#2563eb" if s["id"] == signal_id else "#94a3b8",
                            "shape": "arrowUp", "text": f"Signal {s['score']}"})
    step = 0
    for e in events:
        if e["kind"] in ("double", "ladder_done"):
            step += 1
        if e["kind"] in ("t1", "t2", "stop", "trailing", "time", "invalidated", "delisted", "double",
                         "ladder_done", "risk"):
            t = snap(e["date"])
            if t:
                text = (f"Sell {2 ** step}×" if e["kind"] in ("double", "ladder_done")
                        else "Risk" if e["kind"] == "risk" else e["kind"].upper())
                markers.append({"time": t, "position": "aboveBar",
                                "color": "#f59e0b" if e["kind"] == "risk" else "#7c3aed",
                                "shape": "arrowDown", "text": text})
    markers.sort(key=lambda m: m["time"])
    lines = []
    s = next((x for x in sigs if x["id"] == signal_id), None)
    if s:
        base = s["entry_price"] or s["ref_price"]
        lines = [
            {"price": base, "color": "#2563eb", "title": "Entry"},
        ]
        if s["stop_pct"]:
            lines.append({"price": base * (1 - s["stop_pct"]), "color": "#dc2626", "title": "Stop"})
        if (s.get("exit_rule") or "") == "E":
            # All sell levels of rule E (2x ... 32x) from the actual entry
            from .strategy import EXITS
            for k in range(1, (EXITS["E"].get("ladder_steps") or 5) + 1):
                lines.append({"price": base * 2 ** k, "color": "#16a34a" if k < 5 else "#15803d",
                              "title": f"{2 ** k}× sell " + ("rest" if k == 5 else "half")})
        elif s["t1"] and s["ref_price"]:
            lines.append({"price": base * s["t1"] / s["ref_price"], "color": "#16a34a", "title": "T1"})
        if s["t2"] and s["ref_price"]:
            lines.append({"price": base * s["t2"] / s["ref_price"], "color": "#15803d", "title": "T2"})
        lines += [
        ]
    return {"ticker": ticker, "candles": candles, "volume": volume, "markers": markers, "lines": lines}


def save_journal(signal_id: int, took, price, note: str) -> None:
    import time
    with db() as conn:
        conn.execute(
            "INSERT INTO journal (signal_id, took, price, note, updated) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(signal_id) DO UPDATE SET took = excluded.took, price = excluded.price, "
            "note = excluded.note, updated = excluded.updated",
            (signal_id, took, price, note[:2000], int(time.time())),
        )


def signal_cik(signal_id: int):
    with db() as conn:
        r = conn.execute("SELECT cik FROM signals WHERE id = ?", (signal_id,)).fetchone()
    return r[0] if r else None
