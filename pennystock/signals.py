"""Daily signals: screen, new signals, tracking of open signals and notifications."""

import datetime as dt
import hashlib
import json
import time

from . import config, fmt, metrics, notify, strategy
from .db import db
from .factors import REGIME_LABEL, Regime, load_prices

OPEN_STATES = ("waiting", "open")
STATUS_LABEL = {
    "waiting": "Waiting for entry", "open": "Open", "closed": "Closed", "invalidated": "Invalidated",
    "archived": "Archived (rules updated)",
}


def _buys(conn, cik: int, lo: str, hi: str) -> list:
    return [dict(r) for r in conn.execute(
        """
        SELECT issuer_cik, issuer_ticker, owner_cik, owner_name, is_director, is_officer, officer_title,
               tx_date, filed, shares, price, shares_after, accession
        FROM insider_trades
        WHERE issuer_cik = ? AND tx_code = 'P' AND price > 0 AND shares > 0 AND filed > ? AND filed <= ? AND price < 1000 AND shares * price < 50000000
        ORDER BY filed, tx_date
        """,
        (cik, lo, hi),
    )]


def _snapshot(ev: dict) -> dict:
    m, t = ev["metrics"] or {}, ev["tech"] or {}
    keep_m = ["market_cap", "cash", "cash_date", "runway_months", "dilution_pct", "revenue_ttm", "net_income_ttm",
              "op_cf_ttm", "fscore", "fscore_n", "shares", "exchange", "name", "ncav", "assets_current", "liabilities",
              "fcf_ttm", "capex_ttm", "pb", "equity", "revenue_growth"]
    keep_t = ["close", "date", "ma50", "above_ma50", "dist_52w_high", "adv20", "atr20_pct", "max_ret20", "spread"]
    flags = []
    for f in m.get("flags", []):
        sev, title, text, anchor = metrics.FLAG_INFO[f["flag"]]
        flags.append({**f, "severity": sev, "title": title, "text": text, "anchor": anchor})
    return {
        "score": ev["score"], "grade": ev["grade"], "threshold": ev["threshold"], "regime": ev["regime"],
        "passed": ev["passed"], "signal": ev["signal"],
        "reasons": ev["reasons"], "rejections": ev["rejections"], "buyers": ev["buyers"],
        "levels": ev["levels"], "metrics": {k: m.get(k) for k in keep_m}, "tech": {k: t.get(k) for k in keep_t},
        "flags": flags, "track": ev.get("track", "A"), "ratio": ev.get("ratio"),
        "activists": ev.get("activists", []), "notes": ev.get("notes", []),
    }


def _create_signal(conn, ev: dict, ticker: str, name: str, signal_date: str, track: str = "A") -> int:
    lv = ev["levels"]
    snap = _snapshot(ev)
    core = {
        "cik": ev["cik"], "ticker": ticker, "track": track, "signal_date": signal_date, "score": ev["score"],
        "ref_price": lv["ref"], "stop": lv["stop"], "t1": lv["t1"], "t2": lv["t2"], "snapshot": snap,
    }
    digest = hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    now = int(time.time())
    sid = conn.execute(
        """
        INSERT INTO signals (cik, ticker, name, track, created_at, signal_date, score, grade, threshold, regime,
            ref_price, entry_low, entry_high, stop_pct, stop, t1, t2, cost, hold_days, snapshot, hash, status, exit_rule,
            status_date, last_price, last_date)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting', ?, ?, ?, ?)
        """,
        (ev["cik"], ticker, name, track, now, signal_date, ev["score"], ev["grade"], ev["threshold"], ev["regime"],
         lv["ref"], lv["entry_low"], lv["entry_high"], lv["stop_pct"], lv["stop"], lv["t1"], lv["t2"], lv["cost"],
         lv["hold"], json.dumps(snap, ensure_ascii=False, default=str), digest, lv["rule"], signal_date,
         lv["ref"], (ev["tech"] or {}).get("date")),
    ).lastrowid
    _event(conn, sid, signal_date, "created", lv["ref"], f"Signal created, score {ev['score']}/100")
    return sid


SELL_KINDS = {"t1", "t2", "double", "ladder_done", "stop", "trailing", "time", "delisted", "horizon"}


def signal_channel(sid: int) -> str:
    """Channel of a new signal: Tenbagger Screen Top (P/B < 0.5) -> top, others -> buy."""
    with db() as conn:
        r = conn.execute("SELECT track, snapshot FROM signals WHERE id = ?", (sid,)).fetchone()
    if r and r["track"] == "X":
        pb = (json.loads(r["snapshot"]) or {}).get("ratio")
        if pb is not None and pb < 0.5:
            return "top"
    return "buy"


def _event(conn, sid: int, date: str, kind: str, price, text: str = "") -> None:
    conn.execute(
        "INSERT INTO signal_events (signal_id, date, kind, price, text, created) VALUES (?, ?, ?, ?, ?, ?)",
        (sid, date, kind, price, text, int(time.time())),
    )


def track_daily():
    """Morning run: tracking of open signals (rule E5, benchmarks, sell and risk messages)."""
    updates = update_open()
    return updates, f"{updates} status changes in open signals"


def update_open() -> int:
    """Updates open signals from prices and sends the changes as notifications."""
    today = dt.date.today()
    changes = []
    with db() as conn:
        market_last = conn.execute("SELECT MAX(day) FROM price_days WHERE rows > 0").fetchone()[0]
        sigs = [dict(r) for r in conn.execute("SELECT * FROM signals WHERE status IN ('waiting', 'open')")]
        from . import bench
        bcache = {}
        for s in sigs:
            ps = load_prices(conn, s["ticker"])
            sim = strategy.simulate(ps, s["signal_date"], s["stop_pct"], s["cost"], market_last, "immediate",
                                    s["hold_days"], rule=s.get("exit_rule") or "A")
            seen = {}
            for r in conn.execute("SELECT kind, date FROM signal_events WHERE signal_id = ?", (s["id"],)):
                seen[(r["kind"], r["date"])] = seen.get((r["kind"], r["date"]), 0) + 1
            known = set(seen)
            conn.execute("BEGIN")
            new_events = []
            step, used = 0, {}
            for date, kind, price in sim.get("events", []):
                if kind in ("double", "ladder_done"):
                    step += 1
                text = (ladder_text(step, kind, sim.get("entry_price"), price) if kind in ("double", "ladder_done")
                        else strategy.EVENT_LABEL.get(kind, kind))
                # The same event can repeat on one day (price jumps past 2x and 4x), so counts are compared
                used[(kind, date)] = used.get((kind, date), 0) + 1
                if used[(kind, date)] > seen.get((kind, date), 0):
                    _event(conn, s["id"], date, kind, price, text)
                    new_events.append((date, kind, price, text))
            status = s["status"]
            if sim["status"] == "open":
                status = "open"
            elif sim["status"] == "closed":
                status = "closed"

            # New red flag on an open signal (e.g. a share offering): a WARNING, not a sale. Tracking
            # continues under rule E as in the 25-year study (the user decides about selling).
            if status == "open":
                snap = json.loads(s["snapshot"])
                before = {f["flag"] for f in snap.get("flags", []) if f.get("severity") == "red"}
                warned = " ".join(r[0] or "" for r in conn.execute(
                    "SELECT text FROM signal_events WHERE signal_id = ? AND kind = 'risk'", (s["id"],)))
                m = metrics.compute_one(conn, s["cik"], today)
                now_red = [metrics.FLAG_INFO[f["flag"]][1] for f in m["flags"]
                           if metrics.FLAG_INFO[f["flag"]][0] == "red" and f["flag"] not in before]
                fresh = [t for t in dict.fromkeys(now_red) if t not in warned]
                rdate = sim.get("last_date") or today.isoformat()
                if fresh and ("risk", rdate) not in known:
                    _event(conn, s["id"], rdate, "risk", sim.get("last_price"),
                           f"New risk flag: {', '.join(fresh)}. Tracking continues, the decision to sell is yours.")
                    new_events.append((rdate, "risk", sim.get("last_price")))

            # Confirmation: new insider buys while the signal is open
            last_conf = conn.execute(
                "SELECT MAX(date) FROM signal_events WHERE signal_id = ? AND kind IN ('created', 'confirmation')",
                (s["id"],)).fetchone()[0] or s["signal_date"]
            more = _buys(conn, s["cik"], last_conf, today.isoformat())
            if more and status in OPEN_STATES:
                value = sum(b["shares"] * b["price"] for b in more)
                who = ", ".join(sorted({b["owner_name"] or "?" for b in more}))[:200]
                _event(conn, s["id"], today.isoformat(), "confirmation", None,
                       f"New insider buys {fmt.usd(value)}: {who}")
                new_events.append((today.isoformat(), "confirmation", None))

            conn.execute(
                """
                UPDATE signals SET status = ?, status_date = ?, entry_date = ?, entry_price = ?, exit_date = ?,
                    exit_reason = ?, ret_net = ?, max_gain = ?, max_dd = ?, last_price = ?, last_date = ?, t1_hit = ?
                WHERE id = ?
                """,
                (status, today.isoformat() if status != s["status"] else s["status_date"], sim.get("entry_date"),
                 sim.get("entry_price"), sim.get("exit_date"), sim.get("exit_reason"), sim.get("ret_net"),
                 sim.get("max_gain"), sim.get("max_dd"), sim.get("last_price") or s["last_price"],
                 sim.get("last_date") or s["last_date"], int(bool(sim.get("t1_hit"))), s["id"]),
            )
            # Benchmark: a typical sub-$5 stock over the same days (median, see bench.py)
            bres = bench.penny_basket(conn, sim.get("entry_date"), sim.get("exit_date") or sim.get("last_date"), bcache)
            conn.execute("UPDATE signals SET bench_med = ?, bench_n = ? WHERE id = ?",
                         (bres["median"] if bres else None, bres["n"] if bres else None, s["id"]))
            conn.execute("COMMIT")
            if new_events:
                changes.append((s["id"], new_events))
    with db() as conn:
        track_of = {r[0]: r[1] for r in conn.execute("SELECT id, track FROM signals WHERE status != 'archived'")}
    for sid, events in changes:
        if track_of.get(sid) != "X":
            continue   # changes in research tracks go to the website only
        # Sell moments to their own channel, confirmations to the signals channel.
        # The entry event is only shown on the signal page, not sent as a notification.
        sell = [e for e in events if e[1] in SELL_KINDS]
        risk = [e for e in events if e[1] == "risk"]
        other = [e for e in events if e[1] not in SELL_KINDS and e[1] not in ("risk", "entry")]
        for e in sell:   # every sale as its own message
            notify.safe_send("sell", embeds=update_embeds(sid, [e]))
            time.sleep(0.5)
        for e in risk:   # warning to the same channel as the original signal (TOP or BUY)
            notify.safe_send(signal_channel(sid), embeds=update_embeds(sid, [e]))
        if other:
            notify.safe_send("signals", embeds=update_embeds(sid, other))
        time.sleep(0.5)
    return sum(len(e) for _s, e in changes)


# ---------- notification messages ----------

def _f(v, kind="price"):
    if v is None:
        return "–"
    if kind == "price":
        return notify._price(v)
    if kind == "usd":
        return notify._usd(v)
    if kind == "pct":
        return f"{v * 100:+.0f}%"
    return str(v)


def _history_line(track: str = "X") -> str:
    return "Research tracks have been retired."


def levels_text(lv: dict, hold_days) -> str:
    """Levels as text according to the sell rule (stop and targets may be missing)."""
    parts = [f"Entry {_f(lv['entry_low'])}–{_f(lv['entry_high'])}"]
    if lv.get("stop"):
        parts.append(f"Stop {_f(lv['stop'])} (−{lv['stop_pct'] * 100:.0f}%)")
    else:
        parts.append("No stop")
    if lv.get("rule") == "E":
        parts.append(f"Double {_f(lv['t1'])}: sell half, then half of the remainder at every further double, and the rest at 32×")
    elif lv.get("t1"):
        frac = int(round((lv.get("t1_frac") or 0.5) * 100))
        parts.append(f"T1 {_f(lv['t1'])} (+{(lv['t1'] / lv['ref'] - 1) * 100:.0f}%, sell {frac}%)")
    if lv.get("t2"):
        parts.append(f"T2 {_f(lv['t2'])} (+{(lv['t2'] / lv['ref'] - 1) * 100:.0f} %)")
    parts.append(f"Time limit {hold_days} trading days" if hold_days else "No time limit: the rest is held")
    return " · ".join(parts)


REGIME_HELP = {
    "green": "Small caps are in an uptrend.",
    "neutral": "No clear direction.",
    "red": "Small caps are falling. Does not block the signal: in testing the screen worked best after crashes, "
           "but the price can still fall before it turns.",
}


def _num(v, digits=2) -> str:
    return "–" if v is None else f"{v:.{digits}f}"


def _ladder_text(lv: dict, hold_days) -> str:
    """Sell rule levels on their own lines (a clear notification card)."""
    rows = [f"**Buy:** {_f(lv['entry_low'])} – {_f(lv['entry_high'])}"]
    rows.append(f"**Stop:** {_f(lv['stop'])} (−{lv['stop_pct'] * 100:.0f}%)" if lv.get("stop") else "**Stop:** none")
    if lv.get("rule") == "E" and lv.get("t1"):
        t1 = lv["t1"]
        rows += [
            f"**2× {_f(t1)}** → sell half",
            f"**4× {_f(t1 * 2)}** → sell half of the remainder",
            f"**8× {_f(t1 * 4)}** → sell half again",
            f"**16× {_f(t1 * 8)}** → sell half again",
            f"**32× {_f(t1 * 16)}** → **sell everything left, trade complete**",
        ]
    else:
        if lv.get("t1"):
            frac = int(round((lv.get("t1_frac") or 0.5) * 100))
            rows.append(f"**T1 {_f(lv['t1'])}** (+{(lv['t1'] / lv['ref'] - 1) * 100:.0f}%) → sell {frac}%")
        if lv.get("t2"):
            rows.append(f"**T2 {_f(lv['t2'])}** (+{(lv['t2'] / lv['ref'] - 1) * 100:.0f}%) → sell the rest")
        rows.append(f"**Time limit:** {hold_days} trading days" if hold_days else "**Time limit:** none, the rest is held")
    return "\n".join(rows)


def signal_embeds(sid: int) -> list:
    with db() as conn:
        s = dict(conn.execute("SELECT * FROM signals WHERE id = ?", (sid,)).fetchone())
    snap = json.loads(s["snapshot"])
    m, lv = snap["metrics"], snap["levels"]
    track = s.get("track") or "A"
    from .tracks import TRACKS
    esc = notify.esc
    url = f"{config.PUBLIC_URL}/c/{s['cik']}?s={s['id']}"
    ratio = snap.get("ratio")
    top = track == "X" and ratio is not None and ratio < 0.5
    reasons = snap["reasons"]

    # Conditions (✓ lines) and extra information separately, each on its own line
    checks = [esc(r["text"]) for r in reasons if r["text"].startswith("✓")]
    extra = []
    for r in reasons:
        if r["text"].startswith("✓") or r["points"] == 40:
            continue
        pts = f" **({r['points']:+d})**" if r["points"] else ""
        extra.append(f"• {esc(r['text'])}{pts}")

    runway = f"{m['runway_months']:.0f} kk" if m.get("runway_months") is not None else (
        "no cash burn" if (m.get("op_cf_ttm") or 0) > 0 else "–")
    fs = f"{m['fscore']}/{m['fscore_n']}" if m.get("fscore") is not None else "–"
    dil = m.get("dilution_pct")
    key = [f"**Market cap:** {_f(m.get('market_cap'), 'usd')}"]
    if track == "X":
        fcf, mcap = m.get("fcf_ttm"), m.get("market_cap")
        fy = f" (FCF yield {fcf / mcap * 100:.0f}%)" if fcf and mcap else ""
        key += [f"**Free cash flow 12 mo:** {_f(fcf, 'usd')}{fy}",
                f"**P/B:** {_num(m.get('pb'))}" + (" ⭐" if top else "")]
    elif track == "V" and ratio is not None:
        key += [f"**NCAV:** {_f(m.get('ncav'), 'usd')}", f"**Market cap / NCAV:** {ratio * 100:.0f}%"]
    key += [
        f"**Cash:** {_f(m.get('cash'), 'usd')} (runway: {runway})",
        f"**Revenue 12 mo:** {_f(m.get('revenue_ttm'), 'usd')}",
        f"**Revenue growth:** {_f(m.get('revenue_growth'), 'pct')}",
        f"**Share count change 12 mo:** " + ("–" if dil is None else f"{dil:+.0f}%"),
        f"**F-score:** {fs}",
    ]

    fields = []
    if checks:
        fields.append({"name": "✅ All conditions met", "value": "\n".join(checks)[:1024], "inline": False})
    if extra:
        fields.append({"name": "💡 Extra information" if track == "X" else "💡 Reasons",
                       "value": "\n".join(extra)[:1024], "inline": False})
    buyers = [f"• **{esc(b['name'])}** ({esc(b['role'] or '–')})\n   {notify._n(b['shares'])} shares · {notify._usd(b['value'])}"
              f" · {strategy.KIND_LABEL.get(b['kind'], b['kind'])}" for b in snap["buyers"][:6]]
    if buyers:
        fields.append({"name": "👥 Buyers (30 days)", "value": "\n".join(buyers)[:1024], "inline": False})
    acts = [f"• **{notify._date(a['filed'])}:** {esc(', '.join(a['filers'][:3]))}" for a in snap.get("activists", [])]
    if acts:
        fields.append({"name": "🦈 Activists (13D filings)", "value": "\n".join(acts)[:1024], "inline": False})
    # SEC background: the main findings from filings (extra information, does not affect the signal)
    try:
        from . import sec_bg
        with db() as conn:
            secres = sec_bg.analyze(conn, s["cik"], s["signal_date"], m)
        fields.append({"name": "📑 SEC background (12 mo, does not affect the signal)",
                       "value": (sec_bg.filing_lines(secres) + "\nChecklist and links on the signal page.")[:1024],
                       "inline": False})
    except Exception:   # noqa: BLE001 - the card is sent even if the background analysis fails
        pass
    fields.append({"name": "📊 Key figures", "value": "\n".join(key)[:1024], "inline": False})
    rule_label = strategy.EXITS.get(lv.get("rule") or "A", strategy.EXITS["A"])["label"]
    fields.append({"name": f"🎯 Sell rule: {rule_label}"[:256], "value": _ladder_text(lv, s["hold_days"])[:1024],
                   "inline": False})
    if track == "X":
        hist = ["**Tenbagger Screen 2000–2020** (simulated, 5-year follow-up, costs included):",
                "• Median **+61%**",
                "• 10x moves **7.1%**",
                "• Crashed more than 90%: **3.6%**",
                "**Comparison:** all sub-$5 stocks, median **−24%**"]
        if top:
            hist.insert(4, "• ⭐ Top (P/B below 0.5): median **+213%** (2000s) / **+44%** (2010s)")
    else:
        hist = [_history_line(track)]
    fields.append({"name": "📜 History (25-year simulated test)" if track == "X" else "📜 History",
                   "value": "\n".join(hist)[:1024], "inline": False})
    warn = [f"• {esc(f['title'])}" for f in snap["flags"] if f["severity"] == "yellow"]
    warn += [f"• {esc(n)}" for n in snap.get("notes") or []]
    if warn:
        fields.append({"name": "⚠️ Note", "value": "\n".join(warn)[:1024], "inline": False})

    if track == "X":
        title = "◎ TENBAGGER SCREEN ⭐ TOP" if top else "◎ TENBAGGER SCREEN SIGNAL"
    else:
        title = "🟢 NEW SIGNAL"
        title += f" · {TRACKS.get(track, TRACKS['X'])['title']}"
    desc = "\n".join([
        f"**{esc(s['ticker'])}** · {esc(s['name'] or '')}",
        "",
        f"💵 **Price:** {_f(s['ref_price'])}",
        f"🏅 **Score:** {s['score']}/100",
        f"🌡️ **Market regime:** {REGIME_LABEL.get(s['regime'], s['regime'] or '–')}",
        f"   _{REGIME_HELP.get(s['regime'], '')}_" if REGIME_HELP.get(s["regime"]) else "",
        "",
        f"[➜ Open signal page]({url})",
    ])
    return [{
        "title": f"{title} · {s['ticker']}"[:256],
        "url": url,
        "description": desc[:4096],
        "color": notify.YELLOW if top else notify.GREEN,
        "fields": fields[:25],
        "footer": {"text": f"Not investment advice · signal #{s['id']} · ID {s['hash'][:12]}"},
    }]


EVENT_STYLE = {
    "entry": ("▶️", notify.BLUE, "Entry filled"),
    "t1": ("🎯", notify.GREEN, "T1 reached: part sold, stop raised to entry price"),
    "t2": ("🏁", notify.GREEN, "T2 reached: position closed"),
    "stop": ("🛑", notify.RED, "Stop triggered"),
    "trailing": ("🔒", notify.YELLOW, "Trailing stop triggered after T1"),
    "time": ("⏱️", notify.GREY, "Time limit expired"),
    "double": ("🚀", notify.GREEN, "Double: sell half of the remainder"),
    "ladder_done": ("🏆", notify.GREEN, "32x reached: sell everything left, trade complete"),
    "risk": ("⚠️", notify.YELLOW, "New risk flag: take a look, tracking continues"),
    "delisted": ("⚠️", notify.RED, "The stock was delisted"),
    "invalidated": ("❌", notify.RED, "Signal invalidated: new risk flag"),
    "confirmation": ("🔷", notify.BLUE, "Confirmation: new insider buys"),
}


def ladder_text(step: int, kind: str, entry, price) -> str:
    """Explains a sell level of rule E: which level it is, what to sell and what remains."""
    n = strategy.EXITS["E"].get("ladder_steps") or 5
    mult = 2 ** step

    def pc(x):
        return f"{x * 100:g}%"

    if kind == "ladder_done" or step >= n:
        return (f"Level {n}/{n}: {mult}× ({_f(price)}). Sell EVERYTHING left ({pc(0.5 ** (n - 1))} of the original). "
                "The trade is complete.")
    left = 0.5 ** step
    nxt = f" Next level {mult * 2}× ({_f(entry * mult * 2)})." if entry else ""
    return (f"Level {step}/{n}: {mult}× ({_f(price)}). Sell half of the remainder (= {pc(left)} of the original). "
            f"You keep {pc(left)}.{nxt}")


def update_embeds(sid: int, events: list) -> list:
    with db() as conn:
        s = dict(conn.execute("SELECT * FROM signals WHERE id = ?", (sid,)).fetchone())
        texts = {(r["kind"], r["date"]): r["text"] for r in conn.execute(
            "SELECT kind, date, text FROM signal_events WHERE signal_id = ?", (sid,))}
    out = []
    url = f"{config.PUBLIC_URL}/c/{s['cik']}?s={s['id']}"
    for ev in events[:5]:
        date, kind, price = ev[0], ev[1], ev[2]
        icon, color, title = EVENT_STYLE.get(kind, ("ℹ️", notify.GREY, kind))
        ret = f" · return now {_f(s['ret_net'], 'pct')}" if s.get("ret_net") is not None else ""
        detail = (ev[3] if len(ev) > 3 else None) or texts.get((kind, date)) or ""
        out.append({
            "title": f"{icon} {notify.esc(s['ticker'])} · {title}",
            "url": url,
            "description": (f"{notify._date(date)} · {_f(price) if price else ''}{ret}\n{notify.esc(detail)}\n"
                            f"[Open signal page]({url})")[:4096],
            "color": color,
            "footer": {"text": f"Signal #{s['id']} · {notify._date(s['signal_date'])} · {s['score']}/100"},
        })
    return out


def reset_open(reason: str = "", track: str = None) -> tuple:
    """Reset: ALL signals of the track (also finished ones) are archived as a compact summary
    ("Reset 2026-11-22"), then deleted with their events, and the screen is calculated again.
    An archive row is about 200 bytes, so history is kept without using disk space.
    """
    from . import views
    now = dt.datetime.now()
    stamp, label = now.strftime("%Y-%m-%d %H:%M"), f"Reset {now:%Y-%m-%d}"
    with db() as conn:
        if track:
            rows = [dict(r) for r in conn.execute("SELECT * FROM signals WHERE track = ?", (track,))]
        else:
            rows = [dict(r) for r in conn.execute("SELECT * FROM signals")]
        ids = [r["id"] for r in rows]
        iwm = load_prices(conn, "IWM")
        conn.execute("BEGIN")
        for r in rows:
            end = r.get("exit_date") or r.get("last_date")
            days = ((dt.date.fromisoformat(end[:10]) - dt.date.fromisoformat(r["entry_date"][:10])).days
                    if end and r.get("entry_date") else None)
            conn.execute(
                "INSERT INTO signal_archive (reset_date, label, signal_id, track, tier, cik, ticker, signal_date, "
                "entry_date, entry_price, last_price, last_date, exit_date, status, exit_reason, ret_net, max_gain, "
                "t1_hit, iwm_ret, days, bench_med) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (stamp, label, r["id"], r["track"], "TOP" if views._is_top(r) else ("BUY" if r["track"] == "X" else r["track"]),
                 r["cik"], r["ticker"], r["signal_date"], r.get("entry_date"), r.get("entry_price"), r.get("last_price"),
                 r.get("last_date"), r.get("exit_date"), r["status"], r.get("exit_reason"), r.get("ret_net"),
                 r.get("max_gain"), r.get("t1_hit"), views._iwm_ret(iwm, r.get("entry_date"), end), days,
                 r.get("bench_med")))
        for sid in ids:
            conn.execute("DELETE FROM signal_events WHERE signal_id = ?", (sid,))
            conn.execute("DELETE FROM journal WHERE signal_id = ?", (sid,))
            conn.execute("DELETE FROM signals WHERE id = ?", (sid,))
        conn.execute("COMMIT")
    from . import tracks
    count2, message2 = tracks.run_daily(trigger_days=30)
    return count2, f"{len(ids)} signals archived ({label}) and deleted · {message2}"
