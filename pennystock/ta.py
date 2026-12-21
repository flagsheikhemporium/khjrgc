# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Technical picture at signal time: EXTRA INFORMATION for the signal page, does not affect the signal.

The interpretations come from QuantConnect study 12 (1,966 Tenbagger Screen signals
2000-2023, exits by rule E5, costs 3%). Figures are E5 medians for 2000-09 / 2010-20 / 2021-23.

Markers:
  ✅ = better in ALL three periods
  ⚠️ = worse in ALL three periods
  🎲 = "gem profile": more 10x moves, but weaker in 2021-23 (penny stock bear market)
  ➖ = no reliable effect or does not separate
"""

import statistics

VOLA_MEDIAN = 0.66   # median 3-month volatility of Tenbagger Screen signals in study 12

# Interpretations. "top" = Top signal (P/B < 0.5), "base" = other Tenbagger Screen signal.
TEXT = {
    "vol_spike": {
        True: ("⚠️", "Volume spike: weaker in every period in testing, both in the whole screen (+35 / +34 / −3%, "
                     "without a spike +125 / +69 / +6%) and in Top (+36 / +44%, without +184 / +96%). "
                     "News or a pump may already be in the price."),
        False: ("✅", "No volume spike: the normal situation, which was better in every period in testing."),
    },
    "drop_1m": {
        ("top", True): ("✅", "Down more than 20% in a month: better in every period in Top "
                             "(+193 / +117 / +24%, without the drop +117 / +47 / +12%)."),
        ("base", True): ("🎲", "Down more than 20% in a month: better in the 2000s and 2010s in the whole screen "
                              "(+152 / +96%), but weaker in 2021–23 (−2%, without the drop +9%)."),
        ("top", False): ("➖", "No big monthly drop: a slightly weaker group in Top (+117 / +47 / +12%)."),
        ("base", False): ("➖", "No big monthly drop (+83 / +50 / +9%)."),
    },
    "vola": {
        ("top", True): ("✅", "High volatility: better in every period in Top "
                             "(+191 / +116 / +24%, low +52 / +49 / +18%). The swings are large in both directions."),
        ("base", True): ("🎲", "High volatility: better in the 2000s and 2010s in the whole screen (+151 / +100%), "
                              "but weaker in 2021–23 (−3%, low +9%)."),
        ("top", False): ("➖", "Low volatility: steadier, but a weaker group in Top (+52 / +49 / +18%)."),
        ("base", False): ("➖", "Low volatility: steadier, fewer 10x moves (+34 / +48 / +9%)."),
    },
    "crashed": {
        True: ("🎲", "More than 80% below the 52-week high: gem profile. 10x moves 26% / 17% (whole screen 10% / 5%), "
                    "median +198 / +141%, but −31% in 2021–23. Big opportunity and big risk."),
        False: ("➖", "Has not collapsed from the 52-week high (+94 / +60 / +6%)."),
    },
    "rsi": {
        "low": ("🎲", "RSI below 30 (oversold): more 10x moves (16% / 8%, in Top 28% / 15%), "
                     "but weaker in the whole screen in 2021–23 (−5%)."),
        "high": ("➖", "RSI above 50: fewer 10x moves (3% / 5%), median +65 / +52 / +6%."),
        "mid": ("➖", "RSI 30–50: middle ground, no test group of its own."),
    },
    "macd": {
        True: ("➖", "MACD above its signal line: a small edge in the whole screen, but not consistent in Top. "
                    "No reliable effect."),
        False: ("➖", "MACD below its signal line: no reliable effect."),
    },
    "ma50": {
        True: ("➖", "Price above the 50-day average: rare in the Tenbagger Screen, no consistent difference."),
        False: ("➖", "Price below the 50-day average: common, because the screen buys near the low."),
    },
    "ma200": {
        True: ("➖", "Price above the 200-day average: rare (under 5% of signals), does not separate."),
        False: ("➖", "Price below the 200-day average: almost all signals, does not separate."),
    },
}


def _ema(vals, n):
    k = 2.0 / (n + 1)
    out, e = [], None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


def indicators(closes: list, volumes: list) -> dict:
    """Same calculations as in study 12. closes and volumes oldest first, last = signal day."""
    c = [x for x in closes if x and x > 0]
    if len(c) < 60 or len(volumes) < len(closes):
        return {}
    v = [vol or 0 for x, vol in zip(closes, volumes) if x and x > 0]
    last = c[-1]
    out = {}
    gains = [max(c[i] - c[i - 1], 0.0) for i in range(1, len(c))]
    losses = [max(c[i - 1] - c[i], 0.0) for i in range(1, len(c))]
    ag, al = sum(gains[:14]) / 14, sum(losses[:14]) / 14
    for g, lo in zip(gains[14:], losses[14:]):
        ag, al = (ag * 13 + g) / 14, (al * 13 + lo) / 14
    out["rsi"] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    macd = [a - b for a, b in zip(_ema(c, 12), _ema(c, 26))]
    out["macd"] = macd[-1] > _ema(macd, 9)[-1]
    out["ma50"] = last > sum(c[-50:]) / 50 if len(c) >= 50 else None
    out["ma200"] = last > sum(c[-200:]) / 200 if len(c) >= 200 else None
    dv = [x * y for x, y in zip(c, v)]
    base = sum(dv[-63:]) / 63 if len(dv) >= 63 else 0
    out["vol_spike"] = (sum(dv[-5:]) / 5 >= 2 * base) if base > 0 else None
    out["drop_1m"] = (last / c[-22] - 1 <= -0.20) if len(c) >= 22 else None
    out["drop_1m_pct"] = last / c[-22] - 1 if len(c) >= 22 else None
    rets = [c[i] / c[i - 1] - 1 for i in range(max(1, len(c) - 63), len(c))]
    out["vola_val"] = statistics.pstdev(rets) * 252 ** 0.5 if len(rets) > 20 else None
    out["vola"] = out["vola_val"] > VOLA_MEDIAN if out["vola_val"] is not None else None
    hi = max(c[-252:])
    out["from_high"] = last / hi - 1
    out["crashed"] = out["from_high"] <= -0.80 if len(c) >= 200 else None
    return out


def signal_ta(ps, date: str, top: bool) -> dict:
    """Technical picture on the signal day with interpretations. ps = PriceSeries."""
    if ps is None or not len(ps):
        return {"rows": [], "note": "No price data."}
    i = ps.index_on_or_before(date)
    if i is None:
        return {"rows": [], "note": "No price data for the signal day."}
    lo = max(0, i - 299)
    ind = indicators(list(ps.c[lo:i + 1]), list(ps.v[lo:i + 1]))
    if not ind:
        return {"rows": [], "note": "Too little price history (under 60 days)."}
    tier = "top" if top else "base"
    rows = []

    def add(name, value, mark_text):
        mark, text = mark_text
        rows.append({"name": name, "value": value, "mark": mark, "text": text})

    if ind.get("vol_spike") is not None:
        add("Volume spike", "yes" if ind["vol_spike"] else "no", TEXT["vol_spike"][ind["vol_spike"]])
    if ind.get("drop_1m") is not None:
        add("Change over a month", f"{ind['drop_1m_pct'] * 100:+.0f}%",
            TEXT["drop_1m"][(tier, ind["drop_1m"])])
    if ind.get("vola") is not None:
        add("Volatility (3 months)", f"{ind['vola_val'] * 100:.0f}%/yr (limit {VOLA_MEDIAN * 100:.0f}%)",
            TEXT["vola"][(tier, ind["vola"])])
    if ind.get("crashed") is not None:
        add("Distance from 52-week high", f"{ind['from_high'] * 100:.0f}%", TEXT["crashed"][ind["crashed"]])
    r = ind["rsi"]
    add("RSI(14)", f"{r:.0f}", TEXT["rsi"]["low" if r < 30 else "high" if r > 50 else "mid"])
    add("MACD", "above signal line" if ind["macd"] else "below signal line", TEXT["macd"][ind["macd"]])
    if ind.get("ma50") is not None:
        add("50-day average", "price above" if ind["ma50"] else "price below", TEXT["ma50"][ind["ma50"]])
    if ind.get("ma200") is not None:
        add("200-day average", "price above" if ind["ma200"] else "price below", TEXT["ma200"][ind["ma200"]])
    counts = {m: sum(1 for x in rows if x["mark"] == m) for m in ("✅", "⚠️", "🎲")}
    return {"rows": rows, "counts": counts, "date": ps.dates[i], "note": None}
