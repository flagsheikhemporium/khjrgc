# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
# region imports
from AlgorithmImports import *
from collections import deque
import statistics
# endregion

# Study 12: technical analysis inside the Tenbagger Screen (2000-2025)
#
# For every signal 300 days of daily prices are fetched and technical factors at signal time are calculated.
# Then yes/no groups are compared:
#   RSI_UNDER30  RSI(14) under 30 (oversold)          vs RSI_OVER50  RSI(14) over 50
#   MACD_UP      MACD above its signal line           vs MACD_DOWN
#   OVER_MA50    price above the 50-day average       vs UNDER_MA50
#   OVER_MA200   price above the 200-day average      vs UNDER_MA200
#   VOL_SPIKE    5-day average volume at least 2x the 3-month average  vs VOL_NORMAL
#   DROP_MONTH   price down over 20% in the last month  vs NO_DROP
#   VOLA_LOW     3-month volatility below the median of all signals  vs VOLA_HIGH
#   CRASHED      over 80% below the 52-week high      vs NOT_CRASHED
# Exit: rule E5. Costs 3%. 2000-09 and 2010-20 followed 5 years, 2021-23 24 months. Groups: K10 and TOP.
# Only a factor that is better in ALL three periods is worth considering.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

COST = 0.03
MIN_DOLLAR_VOL = 100000
DEDUPE_MONTHS = 12
HORIZON = 60
STEPS = 5
PERIODS = [("00-09", 2000, 2009, 60), ("10-20", 2010, 2020, 60), ("21-23", 2021, 2023, 24)]
PAIRS = [
    ("RSI_UNDER30", "RSI_OVER50"),
    ("MACD_UP", "MACD_DOWN"),
    ("OVER_MA50", "UNDER_MA50"),
    ("OVER_MA200", "UNDER_MA200"),
    ("VOL_SPIKE", "VOL_NORMAL"),
    ("DROP_MONTH", "NO_DROP"),
    ("VOLA_LOW", "VOLA_HIGH"),
    ("CRASHED", "NOT_CRASHED"),
]
KEY = {
    "RSI_UNDER30": "RSI(14) under 30", "RSI_OVER50": "RSI(14) over 50",
    "MACD_UP": "MACD above its signal line", "MACD_DOWN": "MACD below its signal line",
    "OVER_MA50": "Price above the 50-day average", "UNDER_MA50": "Price below the 50-day average",
    "OVER_MA200": "Price above the 200-day average", "UNDER_MA200": "Price below the 200-day average",
    "VOL_SPIKE": "5-day volume at least 2x the 3-month average", "VOL_NORMAL": "No volume spike",
    "DROP_MONTH": "Down over 20% in a month", "NO_DROP": "Not down over 20% in a month",
    "VOLA_LOW": "3-month volatility below the median", "VOLA_HIGH": "3-month volatility above the median",
    "CRASHED": "Over 80% below the 52-week high", "NOT_CRASHED": "Less than 80% below the 52-week high",
}


def _val(fn):
    try:
        v = fn()
        if v is None or v != v:
            return None
        return float(v)
    except Exception:
        return None


def e5_value(path, H):
    rem, real, step = 1.0, 0.0, 0
    p = path[:H]
    for x in p:
        while rem > 0 and x >= 2 ** (step + 1):
            step += 1
            sold = rem if step >= STEPS else rem * 0.5
            real += sold * 2 ** step
            rem -= sold
        if rem <= 0:
            return real
    return real + rem * (p[-1] if p else 1.0)


def _ema(vals, n):
    k = 2.0 / (n + 1)
    out, e = [], None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


def indicators(closes, volumes):
    """Technical factors at signal time from daily prices (oldest first). Returns a dict or None."""
    if len(closes) < 60:
        return None
    c = closes
    last = c[-1]
    res = {}
    # RSI(14), Wilder's smoothing
    gains, losses = [], []
    for i in range(1, len(c)):
        d = c[i] - c[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = sum(gains[:14]) / 14
    al = sum(losses[:14]) / 14
    for g, l in zip(gains[14:], losses[14:]):
        ag = (ag * 13 + g) / 14
        al = (al * 13 + l) / 14
    res["rsi"] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    # MACD (12, 26, 9)
    macd = [a - b for a, b in zip(_ema(c, 12), _ema(c, 26))]
    sig = _ema(macd, 9)
    res["macd_up"] = macd[-1] > sig[-1]
    res["ma50"] = last > sum(c[-50:]) / 50 if len(c) >= 50 else None
    res["ma200"] = last > sum(c[-200:]) / 200 if len(c) >= 200 else None
    dv = [x * v for x, v in zip(c, volumes)]
    base = sum(dv[-63:]) / 63 if len(dv) >= 63 else None
    res["vol_spike"] = (sum(dv[-5:]) / 5 >= 2 * base) if base else None
    res["drop_1m"] = (last / c[-22] - 1 <= -0.20) if len(c) >= 22 and c[-22] > 0 else None
    rets = [c[i] / c[i - 1] - 1 for i in range(max(1, len(c) - 63), len(c)) if c[i - 1] > 0]
    res["vola"] = statistics.pstdev(rets) * (252 ** 0.5) if len(rets) > 20 else None
    hi = max(c[-252:])
    res["crashed"] = (last / hi - 1 <= -0.80) if hi > 0 else None
    return res


class TechnicalFactorsStudy(QCAlgorithm):

    def initialize(self):
        self.set_start_date(2000, 1, 1)
        self.set_end_date(2025, 12, 31)
        self.set_cash(100000)
        self.add_equity("SPY", Resolution.DAILY)
        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(self.select)
        self.month_ = None
        self.mi = 0
        self.hist = {}
        self.stocks = {}
        self.used = {}
        self.open = {}
        self.everything = []
        self.errors = 0

    def _paths(self, price_map):
        gone_list = []
        for s, items in self.open.items():
            p = price_map.get(s)
            remaining = []
            for e in items:
                if p is None:
                    e["done"] = True
                    continue
                e["path"].append(p / e["entry"])
                if len(e["path"]) >= HORIZON:
                    e["done"] = True
                else:
                    remaining.append(e)
            if remaining:
                self.open[s] = remaining
            else:
                gone_list.append(s)
        for s in gone_list:
            del self.open[s]

    def _daily(self, symbols):
        """Daily prices for all signals of the month in one request: {symbol: (closes, volumes)}."""
        out = {}
        if not symbols:
            return out
        try:
            df = self.history(symbols, 300, Resolution.DAILY)
        except Exception:
            self.errors += 1
            return out
        if df is None or df.empty:
            return out
        lvl = df.index.get_level_values(0)
        for s in symbols:
            try:
                if s not in lvl:
                    continue
                d = df.loc[s]
                out[s] = ([float(x) for x in d["close"].values], [float(x) for x in d["volume"].values])
            except Exception:
                self.errors += 1
        return out

    def select(self, fundamentals):
        key = (self.time.year, self.time.month)
        if key == self.month_:
            return Universe.UNCHANGED
        self.month_ = key
        self.mi += 1
        fl = list(fundamentals)
        price_map = {}
        for f in fl:
            adj = f.adjusted_price
            if adj and adj > 0:
                price_map[f.symbol] = adj
        self._paths(price_map)
        sigs = []
        for f in fl:
            s = f.symbol
            adj = price_map.get(s)
            if adj is None:
                continue
            h = self.hist.get(s)
            if h is None:
                h = self.hist[s] = deque(maxlen=12)
            h.append(adj)
            cap = _val(lambda: f.market_cap) if f.has_fundamental_data else None
            sh = self.stocks.get(s)
            if sh is None:
                sh = self.stocks[s] = deque(maxlen=13)
            sh.append(cap / f.price if cap and f.price and f.price > 0 else None)
            if not (0 < f.price < 5 and f.dollar_volume > MIN_DOLLAR_VOL and f.has_fundamental_data):
                continue
            fy = _val(lambda: f.valuation_ratios.fcf_yield) or 0
            pb = _val(lambda: f.valuation_ratios.pb_ratio) or 0
            low = len(h) >= 6 and adj <= 1.25 * min(h)
            revg = _val(lambda: f.operation_ratios.revenue_growth.one_year)
            if not (fy > 0 and 0 < pb < 1 and low and cap and 0 < cap < 5e8 and (revg is None or revg <= 0.37)):
                continue
            if len(sh) >= 13 and sh[0] and sh[-1] and sh[-1] / sh[0] - 1 > 0.10:
                continue
            prev = self.used.get(s)
            if prev is not None and self.mi - prev < DEDUPE_MONTHS:
                continue
            self.used[s] = self.mi
            sigs.append((s, adj, pb < 0.5))
        daily = self._daily([s for s, _a, _t in sigs])
        for s, adj, top in sigs:
            closes, vols = daily.get(s, ([], []))
            ind = indicators(closes, vols) if closes else None
            e = {"y": self.time.year, "entry": adj, "path": [], "done": False, "top": top, "ind": ind}
            self.open.setdefault(s, []).append(e)
            self.everything.append(e)
        return []

    def _codes(self, ind, vola_med):
        if not ind:
            return set()
        c = set()
        r = ind.get("rsi")
        if r is not None:
            if r < 30:
                c.add("RSI_UNDER30")
            elif r > 50:
                c.add("RSI_OVER50")
        c.add("MACD_UP" if ind.get("macd_up") else "MACD_DOWN")
        if ind.get("ma50") is not None:
            c.add("OVER_MA50" if ind["ma50"] else "UNDER_MA50")
        if ind.get("ma200") is not None:
            c.add("OVER_MA200" if ind["ma200"] else "UNDER_MA200")
        if ind.get("vol_spike") is not None:
            c.add("VOL_SPIKE" if ind["vol_spike"] else "VOL_NORMAL")
        if ind.get("drop_1m") is not None:
            c.add("DROP_MONTH" if ind["drop_1m"] else "NO_DROP")
        if ind.get("vola") is not None and vola_med is not None:
            c.add("VOLA_LOW" if ind["vola"] < vola_med else "VOLA_HIGH")
        if ind.get("crashed") is not None:
            c.add("CRASHED" if ind["crashed"] else "NOT_CRASHED")
        return c

    def on_end_of_algorithm(self):
        volas = [e["ind"]["vola"] for e in self.everything if e["ind"] and e["ind"].get("vola") is not None]
        vola_med = statistics.median(volas) if volas else None
        for e in self.everything:
            e["codes"] = self._codes(e["ind"], vola_med)
        with_ind = sum(1 for e in self.everything if e["ind"])
        self.log(f"PENNYSTOCK signals {len(self.everything)}, with daily data {with_ind}, request errors {self.errors}, "
                 f"median volatility {vola_med * 100 if vola_med else 0:.0f} %/v")

        def line(label, sel_fn):
            cells = []
            for name, y0, y1, H in PERIODS:
                sel = [e for e in self.everything if y0 <= e["y"] <= y1 and (e["done"] or len(e["path"]) >= H) and sel_fn(e)]
                if len(sel) < 10:
                    cells.append(f"{name}: {len(sel)}")
                    continue
                rets = [e5_value(e["path"], H) * (1 - COST) - 1 for e in sel]
                ten = sum(1 for e in sel if e["path"] and max(e["path"][:H]) >= 10) / len(sel)
                cells.append(f"{name}: {len(sel)} {statistics.median(rets) * 100:+.0f}% "
                            f"ka{statistics.fmean(rets) * 100:+.0f}% {sum(1 for r in rets if r > 0) / len(rets) * 100:.0f}% "
                            f"10x {ten * 100:.1f}%")
            self.log(f"PENNYSTOCK TA {label} | " + " | ".join(cells))

        self.log("PENNYSTOCK TA group factor | period: n, E5 median, E5 average, winners %, 10x moves %")
        for gname, gfn in (("K10", lambda e: True), ("TOP", lambda e: e["top"])):
            line(f"{gname} ALL", gfn)
            for a, b in PAIRS:
                line(f"{gname} {a}", lambda e, a=a, gfn=gfn: gfn(e) and a in e["codes"])
                line(f"{gname} {b}", lambda e, b=b, gfn=gfn: gfn(e) and b in e["codes"])
        for k, v in KEY.items():
            self.log(f"PENNYSTOCK key {k}: {v}")
