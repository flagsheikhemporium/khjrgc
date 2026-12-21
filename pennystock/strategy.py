# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Shared strategy code: rejection checks, scoring, price levels and trade simulation.

The insider-buy scoring below is a retired research track kept for its building blocks (the live
signal is the Tenbagger Screen in tracks.py). All decisions use only information public on the day examined.
"""

import datetime as dt
import re
from collections import defaultdict

from . import config, fmt, metrics
from .factors import technicals

# ---------- adjustable values ----------
LOOKBACK_DAYS = 30                      # insider buy window
THRESHOLD = {"green": 55, "neutral": 57, "red": 60}   # signal score limit by market regime (scoring v2)
SCORE_VERSION = 2
# Scoring v2: only factors whose effect pointed the same way in both the development
# and the test period score points. Others are recorded for information with 0 points.
WEIGHTS = {
    "cash_ok": 12,        # +5,5 %
    "fscore_hi": 10,      # +4,0 %
    "cash_mcap": 6,       # +2,9 %
    "above_ma50": 5,      # +2,2 %
    "director": 2,        # +0,8 %
    "yellow": -6,         # -2,7 %
    "value500": -4,       # -3,2 %
    "bigbuy": -8,         # -6,4 %
    "cluster3": 0, "cluster2": 0, "value100": 0, "value25": 0, "senior": 0, "fscore_mid": 0,
    "near_high": 0,       # inconsistent
    "opportunistic": 0, "routine": 0,   # confounded with time (no classification for the first data year)
    "lottery": 0,         # rejects outright (see evaluate)
}
HOLD_DAYS = 126                         # time limit in trading days (about 6 months)
T1_MULT, T2_MULT = 2.0, 3.0             # targets: +100% and +200%
TRAIL = 0.75                            # after T1 a trailing stop at 75% of the highest close
TREND_WAIT_DAYS = 60                    # maximum wait for trend confirmation
SLIPPAGE = 0.005                        # commission + price movement, round trip
MIN_COST = 0.01
MIN_PRICE = 0.05

SENIOR = re.compile(r"\b(ceo|cfo|president|chief executive|chief financial|chairman)\b", re.IGNORECASE)

# ---------- sell rules (live signals use rule E) ----------
EXITS = {
    "A": {"label": "A · stop 20–40%, T1 +100%, T2 +200%", "short": "Stop + distant targets",
          "stop": "atr", "t1": 2.0, "t1_frac": 0.5, "t2": 3.0, "trail": 0.75, "hold": 126},
    "B": {"label": "B · stop 35%, sell half at +40%, trail the rest", "short": "Early profit",
          "stop": 0.35, "t1": 1.4, "t1_frac": 0.5, "t2": None, "trail": 0.80, "hold": 126},
    "C": {"label": "C · no stop, sell after 3 months", "short": "Hold 3 months",
          "stop": None, "t1": None, "t1_frac": 0.0, "t2": None, "trail": None, "hold": 63},
    "D": {"label": "D · no stop, sell after 6 months", "short": "Hold 6 months",
          "stop": None, "t1": None, "t1_frac": 0.0, "t2": None, "trail": None, "hold": 126},
    # Doubling ladder: when the price doubles (2x, 4x, 8x, 16x) half of the remainder is sold and
    # the rest at 32x (5th level), which completes the trade. No stop and no time limit. A backtest
    # values the remainder at 6 months (HORIZON), because some measuring point has to be chosen.
    "E": {"label": "E · sell half at every double, the rest at 32x", "short": "Half off at doubles, rest at 32x",
          "stop": None, "t1": None, "t1_frac": 0.5, "t2": None, "trail": None, "hold": None, "ladder": 2.0,
          "ladder_steps": 5},
}
HORIZON = 126   # backtest measuring point for the rule without a time limit (6 months)
DEFAULT_EXIT = "A"


def get_setting(key: str, default=None):
    from .db import db
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_setting(key: str, value) -> None:
    import time as _t
    from .db import db
    with db() as conn:
        conn.execute("INSERT INTO settings (key, value, updated) VALUES (?, ?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated = excluded.updated",
                     (key, str(value), int(_t.time())))


def _exit_key(track: str) -> str:
    return "active_exit" if track == "A" else f"active_exit_{track}"


def _passed_key(track: str) -> str:
    return "track_a_passed" if track == "A" else f"track_{track}_passed"


def active_exit(track: str = "A") -> str:
    # Tenbagger Screen: always doubling rule E (tested on 25 years of data)
    if track == "X":
        return "E"
    rule = get_setting(_exit_key(track), DEFAULT_EXIT if track == "A" else "D")
    return rule if rule in EXITS else DEFAULT_EXIT


def track_validated(track: str = "A") -> bool:
    return get_setting(_passed_key(track), "0") == "1"


def track_a_validated() -> bool:
    return track_validated("A")


def min_dollar_volume(price: float) -> float:
    return 100_000 if price < 1 else 250_000


def grade(score: int) -> str:
    return "A" if score >= 75 else "B" if score >= 60 else "C"


KIND_LABEL = {"opportunistic": "opportunistic", "routine": "routine", "unknown": "no history"}


# ---------- rejection checks ----------

SCREEN_RULES = {
    "price": "Price outside tracking range", "fscore": "Weak F-score (≤ 2)", "illiquid": "Too little trading",
    "history": "Under 60 days of price history", "lottery": "Lottery effect (daily gain > 40%)",
    **{f"flag:{k}": v[1] for k, v in metrics.FLAG_INFO.items() if v[0] == "red"},
}


def screen_checks(m: dict, t: dict, price: float) -> list:
    """Rejection rules: list of (code, text). Empty = passed."""
    out = []
    if price >= config.SCOPE_MAX_PRICE:
        out.append(("price", f"Price ${price:.2f} is above the tracking limit ${config.SCOPE_MAX_PRICE:g}"))
    if price < MIN_PRICE:
        out.append(("price", "Price below $0.05"))
    for f in m["flags"]:
        info = metrics.FLAG_INFO[f["flag"]]
        if info[0] == "red":
            out.append((f"flag:{f['flag']}", f"{info[1]}: {info[2]}"))
    if m.get("fscore") is not None and m["fscore"] <= 2:
        out.append(("fscore", f"Weak F-score {m['fscore']}/{m['fscore_n']}"))
    if t["adv20"] < min_dollar_volume(price):
        out.append(("illiquid", f"Too little trading: daily dollar volume {fmt.usd(t['adv20'])}"))
    if t["days"] < 60:
        out.append(("history", "Under 60 days of price history"))
    if t["max_ret20"] > 0.40:
        # Backtest: lottery effect about -20% vs the benchmark in both periods
        out.append(("lottery", f"Lottery effect: daily gain {t['max_ret20'] * 100:.0f}% within the last month"))
    return out


def hard_screen(m: dict, t: dict, price: float) -> list:
    """Rejection checks shared by all tracks: returns the reasons as text (empty = passed)."""
    return [text for _code, text in screen_checks(m, t, price)]


def stop_pct_for(rule: str, t: dict):
    """Stop percentage of the sell rule (None = no stop)."""
    cfg = EXITS[rule]
    if cfg["stop"] == "atr":
        atr = (t or {}).get("atr20_pct") or 0.10
        return min(0.40, max(0.20, 3 * atr))
    return cfg["stop"]


def levels(price: float, t: dict, rule: str = None) -> dict:
    rule = rule if rule in EXITS else active_exit()
    cfg = EXITS[rule]
    stop_pct = stop_pct_for(rule, t)
    return {
        "rule": rule,
        "ref": price,
        "entry_low": price * 0.97,
        "entry_high": price * 1.05,
        "stop_pct": stop_pct,
        "stop": price * (1 - stop_pct) if stop_pct else None,
        "t1": price * (cfg["t1"] or cfg.get("ladder")) if (cfg["t1"] or cfg.get("ladder")) else None,
        "t1_frac": cfg["t1_frac"],
        "t2": price * cfg["t2"] if cfg["t2"] else None,
        "hold": cfg["hold"],
        "cost": max(MIN_COST, ((t or {}).get("spread") or 0.0) + SLIPPAGE),
    }


# ---------- trade simulation ----------

def simulate(ps, signal_date: str, stop_pct, cost: float, market_last: str,
             variant: str = "immediate", hold: int = None, rule: str = "A", horizon: int = None) -> dict:
    """Simulates a trade under the sell rule. Conservative: the stop is checked before targets.

    horizon: measuring point for rules without a time limit (E). None in live tracking, in which
    case the remainder under rule E stays open for as long as the stock is listed.
    """
    cfg = EXITS.get(rule) or EXITS["A"]
    hold = hold or cfg["hold"]
    ladder = cfg.get("ladder")
    out = {"status": "pending", "variant": variant, "rule": rule, "events": []}
    if ps is None or not len(ps):
        out["status"] = "no_data"
        return out
    first = ps.index_after(signal_date)
    if first is None:
        return out  # no next trading day yet

    entry_idx = None
    if variant == "immediate":
        entry_idx = first
    else:
        start = first - 1
        for j in range(max(start, 0), min(start + TREND_WAIT_DAYS, len(ps) - 1)):
            t = technicals(ps, j)
            if t["ma20"] and ps.c[j] > t["ma20"] and t["ma20_rising"]:
                entry_idx = j + 1
                break
        if entry_idx is None:
            waited = len(ps) - 1 - start
            out["status"] = "waiting" if waited < TREND_WAIT_DAYS and ps.dates[-1] >= market_last else "no_entry"
            return out

    entry = ps.o[entry_idx] or ps.c[entry_idx]
    if not entry or entry <= 0:
        out["status"] = "no_data"
        return out
    inf = float("inf")
    stop = entry * (1 - stop_pct) if stop_pct else 0.0
    t1 = entry * cfg["t1"] if cfg["t1"] else inf
    t2 = entry * cfg["t2"] if cfg["t2"] else inf
    frac = cfg["t1_frac"] or 0.0
    trail = cfg["trail"]
    remaining, realized = 1.0, 0.0
    t1_hit = False
    highest = entry
    max_h, min_l = entry, entry
    exit_idx = exit_reason = None
    events = [(ps.dates[entry_idx], "entry", entry)]
    next_double = entry * ladder if ladder else inf
    steps_max, steps = cfg.get("ladder_steps"), 0

    for j in range(entry_idx, len(ps)):
        o, h, l, c = ps.o[j] or ps.c[j], ps.h[j], ps.l[j], ps.c[j]
        max_h, min_l = max(max_h, h), min(min_l, l)
        if stop > 0 and o <= stop:
            realized += remaining * o / entry
            remaining, exit_idx = 0.0, j
            exit_reason = "trailing" if t1_hit else "stop"
            events.append((ps.dates[j], exit_reason, o))
            break
        if stop > 0 and l <= stop:
            realized += remaining * stop / entry
            remaining, exit_idx = 0.0, j
            exit_reason = "trailing" if t1_hit else "stop"
            events.append((ps.dates[j], exit_reason, stop))
            break
        if not t1_hit and h >= t1:
            px = max(o, t1)
            realized += frac * px / entry
            remaining, t1_hit = 1.0 - frac, True
            if cfg.get("breakeven", True):
                stop = max(stop, entry)   # A and B: stop for the remainder at entry price
            events.append((ps.dates[j], "t1", px))
        if t1_hit and h >= t2 and remaining > 0:
            px = max(o, t2)
            realized += remaining * px / entry
            remaining, exit_idx, exit_reason = 0.0, j, "t2"
            events.append((ps.dates[j], "t2", px))
            break
        while ladder and remaining > 0 and h >= next_double:
            # Double: half of the remainder is sold, the next level is again twice as high
            px = max(o, next_double)
            steps += 1
            t1_hit = True
            next_double *= ladder
            if steps_max and steps >= steps_max:
                # Last level (32x): the rest is sold, trade complete
                realized += remaining * px / entry
                remaining, exit_idx, exit_reason = 0.0, j, "ladder_done"
                events.append((ps.dates[j], "ladder_done", px))
                break
            sold = remaining * frac
            realized += sold * px / entry
            remaining -= sold
            events.append((ps.dates[j], "double", px))
        if exit_idx is not None:
            break
        highest = max(highest, c)
        if t1_hit and trail:
            stop = max(stop, highest * trail)
        if hold and j - entry_idx + 1 >= hold:
            realized += remaining * c / entry
            remaining, exit_idx, exit_reason = 0.0, j, "time"
            events.append((ps.dates[j], "time", c))
            break
        if horizon and not hold and j - entry_idx + 1 >= horizon:
            # Measuring point: the remainder is valued at the day's close (it is not actually sold)
            realized += remaining * c / entry
            remaining, exit_idx, exit_reason = 0.0, j, "horizon"
            events.append((ps.dates[j], "horizon", c))
            break

    last = len(ps) - 1
    if exit_idx is None:
        # Price data ended: either the trade is still open or the stock was delisted
        delisted = (dt.date.fromisoformat(market_last) - dt.date.fromisoformat(ps.dates[last])).days > 10
        if delisted:
            realized += remaining * ps.c[last] / entry
            remaining, exit_idx, exit_reason = 0.0, last, "delisted"
            events.append((ps.dates[last], "delisted", ps.c[last]))
    gross_now = realized + remaining * ps.c[last] / entry - 1 if exit_idx is None else realized - 1
    out.update({
        "status": "closed" if exit_idx is not None else "open",
        "entry_date": ps.dates[entry_idx],
        "entry_price": entry,
        "exit_date": ps.dates[exit_idx] if exit_idx is not None else None,
        "exit_reason": exit_reason,
        "ret_gross": gross_now,
        "ret_net": (1 + gross_now) * (1 - cost) - 1,
        "max_gain": max_h / entry - 1,
        "max_dd": min_l / entry - 1,
        "days": (exit_idx if exit_idx is not None else last) - entry_idx + 1,
        "last_price": ps.c[last],
        "last_date": ps.dates[last],
        "t1_hit": t1_hit,
        "stop_now": stop if stop > 0 else None,
        "events": events,
    })
    return out


EXIT_LABEL = {
    "stop": "Stop triggered", "trailing": "Trailing stop after profit", "t2": "T2 reached",
    "time": "Time limit expired", "delisted": "Delisted", "invalidated": "Invalidated",
    "archived": "Archived: rules updated",
    "horizon": "Valued at 6 months (remainder still held)",
    "ladder_done": "32x reached: the rest sold, trade complete",
}
EVENT_LABEL = {"entry": "Entry", "t1": "T1 reached (part sold)",
               "double": "Double: half sold", "risk": "Risk warning (tracking continues)", **EXIT_LABEL}
