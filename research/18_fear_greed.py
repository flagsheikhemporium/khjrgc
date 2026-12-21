# region imports
from AlgorithmImports import *
from collections import deque
import math
import statistics
# endregion

# Study 18: test of the FEAR & GREED INDEX (2000-2025)
#
# Question: does the market return more after fear than after greed? The index is calculated EXACTLY as in
# pennystock/mood.py, except that the insider gauge is missing (not in QuantConnect's basic data): 6 gauges.
#   momentum    SPY / 125-day average - 1
#   strength    52-week highs vs lows, 10-day sum, (H-L)/(H+L), liquid stocks (>= $1, >= $250,000 volume)
#   breadth     volume of rising stocks / volume of rising + falling stocks, 10 days
#   volatility  SPY 20-day volatility / 250-day volatility (inverted: high = fear)
#   junk        HYG 20-day return - IEF 20-day return (HYG since 2007)
#   safe_haven  SPY 20-day return - TLT 20-day return
# Score: percentile among the previous at most 500 trading days (past data only), at least 60.
# Index = average of the scores when at least 4 gauges are available.
#
# Future returns are measured by index level (5 levels) in three periods:
#   SPY and IWM: 1, 3, 6 and 12 months (21/63/126/252 days), sampled every 5th trading day
#   Penny stocks: median return of liquid sub-$5 stocks over 3 and 12 months, sampled at the start of the month
#
# PASS CRITERIA (set before the run, NOT tuned afterwards):
#   1) SPY 12 months: mean return of "extreme fear" > "extreme greed" in ALL three periods
#   2) Penny stocks 12 months: the same condition on the median
#   3) At least 30 observations at both extremes per period in each, otherwise the period = "no evidence"
# If met: the site may say "tested: fear has historically been a better moment to buy". If not: "no tested edge, a mood
# gauge only". Signals are not changed in either case.
# Result: NOT passed. See docs/RESEARCH.md.
#
# This does NOT trade. Only the PENNYSTOCK summary rows are printed to the Logs tab: no data is exported,
# as required by QuantConnect's terms. Results are simulated history, not a promise of future returns.

WINDOW = 500
MIN_HISTORY = 60
MIN_PARTS = 4
MIN_PRICE = 1.0
MIN_DOLLAR_VOL = 250000
TRACK_DOLLAR_VOL = 100000
SPAN = 251
ETFS = ["SPY", "IWM", "HYG", "IEF", "TLT"]
PERIODS = [("00-09", 2000, 2009), ("10-19", 2010, 2019), ("20-25", 2020, 2025)]
LEVELS = [(25, "extreme_fear"), (45, "fear"), (56, "neutral"), (76, "greed"), (101, "extreme_greed")]
PARTS = [("momentum", False), ("strength", False), ("breadth", False), ("volatility", True),
         ("junk", False), ("safe_haven", False)]
HORIZONS = [("1mo", 21), ("3mo", 63), ("6mo", 126), ("12mo", 252)]


def level(v):
    for lim, name in LEVELS:
        if v < lim:
            return name
    return LEVELS[-1][1]


def percentile(hist, v):
    below = sum(1 for h in hist if h < v)
    equal = sum(1 for h in hist if h == v)
    return 100.0 * (below + 0.5 * equal) / len(hist)


def score_series(dates, raw, inverted):
    out, hist = {}, deque(maxlen=WINDOW)
    for d in dates:
        v = raw.get(d)
        if v is None:
            continue
        if len(hist) >= MIN_HISTORY:
            p = percentile(list(hist) + [v], v)
            out[d] = 100 - p if inverted else p
        hist.append(v)
    return out


def std(xs):
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else None


class FearGreedStudy(QCAlgorithm):

    def initialize(self):
        self.set_start_date(1999, 1, 1)   # a year of warm-up: 52-week highs and 500-day scoring
        self.set_end_date(2025, 12, 31)
        self.set_cash(100000)
        # ETFs also as their own subscriptions: fallback if they are missing from universe data
        self.etf_sym = {t: self.add_equity(t, Resolution.DAILY).symbol for t in ETFS}
        self.etf_od = {t: {} for t in ETFS}
        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(self.select)
        self.state = {}          # symbol -> [k, previous, max queue, min queue]
        self.day = {}            # day -> [highs, lows, rising volume, falling volume]
        self.etf = {t: {} for t in ETFS}
        self.penny = {}          # first day of the month -> {symbol: price}
        self.month_ = None

    def select(self, fundamentals):
        d = self.time.date()
        row = [0, 0, 0.0, 0.0]
        new_month = (d.year, d.month) != self.month_
        snap = {} if new_month else None
        for f in fundamentals:
            c = f.adjusted_price
            if not c or c <= 0:
                continue
            tic = f.symbol.value
            if tic in self.etf:
                self.etf[tic][d] = c
                continue
            dv = f.dollar_volume or 0.0
            if dv < TRACK_DOLLAR_VOL:
                continue
            if snap is not None and 0.5 <= f.price < 5 and dv >= TRACK_DOLLAR_VOL:
                snap[f.symbol] = c
            st = self.state.get(f.symbol)
            if st is None:
                st = [0, None, deque(), deque()]
                self.state[f.symbol] = st
            k, prev, mx, mn = st
            while mx and mx[0][0] < k - SPAN:
                mx.popleft()
            while mn and mn[0][0] < k - SPAN:
                mn.popleft()
            if f.price >= MIN_PRICE and dv >= MIN_DOLLAR_VOL:
                if k >= SPAN:
                    if c > mx[0][1]:
                        row[0] += 1
                    elif c < mn[0][1]:
                        row[1] += 1
                if prev:
                    if c > prev:
                        row[2] += dv
                    elif c < prev:
                        row[3] += dv
            while mx and mx[-1][1] <= c:
                mx.pop()
            mx.append((k, c))
            while mn and mn[-1][1] >= c:
                mn.pop()
            mn.append((k, c))
            st[0], st[1] = k + 1, c
        self.day[d] = row
        if snap is not None:
            self.penny[d] = snap
            self.month_ = (d.year, d.month)
        return Universe.UNCHANGED

    def on_data(self, data):
        for t, sym in self.etf_sym.items():
            bar = data.bars.get(sym)
            if bar:
                self.etf_od[t][self.time.date()] = bar.close

    def on_end_of_algorithm(self):
        for t in ETFS:
            if len(self.etf[t]) < 100 and len(self.etf_od[t]) >= 100:
                self.log(f"PENNYSTOCK FG {t}: in universe data {len(self.etf[t])} rows, using own subscription")
                self.etf[t] = self.etf_od[t]
        spy = self.etf["SPY"]
        dates = sorted(spy)
        self.log(f"PENNYSTOCK FG DATA | days {len(dates)} | ETF rows " +
                 ", ".join(f"{t} {len(self.etf[t])}" for t in ETFS) + f" | penny months {len(self.penny)}")
        raw = {k: {} for k, _ in PARTS}
        closes = [spy[d] for d in dates]
        rets = [None] + [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]

        def r20(series, d, i_map, keys):
            i = i_map.get(d)
            if i is None or i < 20:
                return None
            return series[keys[i]] / series[keys[i - 20]] - 1

        idx = {t: {d: i for i, d in enumerate(sorted(self.etf[t]))} for t in ETFS}
        keys = {t: sorted(self.etf[t]) for t in ETFS}
        for i, d in enumerate(dates):
            if i >= 124:
                raw["momentum"][d] = closes[i] / (sum(closes[i - 124:i + 1]) / 125) - 1
            if i >= 250:
                s250 = std(rets[i - 249:i + 1])
                if s250:
                    raw["volatility"][d] = std(rets[i - 19:i + 1]) / s250
            a = r20(spy, d, idx["SPY"], keys["SPY"])
            b = r20(self.etf["TLT"], d, idx["TLT"], keys["TLT"])
            if a is not None and b is not None:
                raw["safe_haven"][d] = a - b
            h = r20(self.etf["HYG"], d, idx["HYG"], keys["HYG"])
            g = r20(self.etf["IEF"], d, idx["IEF"], keys["IEF"])
            if h is not None and g is not None:
                raw["junk"][d] = h - g
        days = sorted(self.day)
        for k in range(9, len(days)):
            win = [self.day[days[x]] for x in range(k - 9, k + 1)]
            hh, ll = sum(r[0] for r in win), sum(r[1] for r in win)
            up, dn = sum(r[2] for r in win), sum(r[3] for r in win)
            if hh + ll >= 20:
                raw["strength"][days[k]] = (hh - ll) / (hh + ll)
            if up + dn > 0:
                raw["breadth"][days[k]] = up / (up + dn)
        scores = {k: score_series(dates, raw[k], inv) for k, inv in PARTS}
        index = {}
        for d in dates:
            vals = [scores[k][d] for k, _ in PARTS if d in scores[k]]
            if len(vals) >= MIN_PARTS:
                index[d] = sum(vals) / len(vals)
        self.log(f"PENNYSTOCK FG INDEX | days {len(index)} | first {min(index) if index else '-'} | " +
                 " ".join(f"{k} {len(scores[k])}" for k, _ in PARTS))
        lv = {}
        for d, v in index.items():
            lv.setdefault(level(v), 0)
            lv[level(v)] += 1
        self.log("PENNYSTOCK FG LEVEL_DISTRIBUTION | " + " | ".join(f"{n} {lv.get(n, 0)}" for _, n in LEVELS))
        # Distribution of the index over 25 years (summary figures, no data): checks whether the level limits
        # (25/45/56/76) make sense or averaging keeps the index away from the extremes
        vs = sorted(index.values())
        if vs:
            q = lambda p: vs[min(len(vs) - 1, int(p / 100 * len(vs)))]
            self.log("PENNYSTOCK FG DISTRIBUTION | " + " | ".join(f"p{p} {q(p):.0f}" for p in (1, 5, 10, 25, 50, 75, 90, 95, 99))
                     + f" | min {vs[0]:.0f} max {vs[-1]:.0f}")
            for pname, y0, y1 in PERIODS:
                pv = sorted(v for d, v in index.items() if y0 <= d.year <= y1)
                if pv:
                    self.log(f"PENNYSTOCK FG DISTRIBUTION {pname} | p5 {pv[int(0.05 * len(pv))]:.0f} | p50 {pv[len(pv) // 2]:.0f}"
                             f" | p95 {pv[min(len(pv) - 1, int(0.95 * len(pv)))]:.0f}")

        # Future returns of SPY and IWM, sampled every 5th trading day
        for tic in ("SPY", "IWM"):
            ser = self.etf[tic]
            kk = keys[tic]
            ii = idx[tic]
            for hname, hn in HORIZONS:
                cells = []
                for pname, y0, y1 in PERIODS:
                    buckets = {}
                    for n, d in enumerate(dates):
                        if n % 5 or d not in index or not (y0 <= d.year <= y1):
                            continue
                        i = ii.get(d)
                        if i is None or i + hn >= len(kk):
                            continue
                        buckets.setdefault(level(index[d]), []).append(ser[kk[i + hn]] / ser[kk[i]] - 1)
                    cells.append(pname + ": " + ", ".join(
                        f"{n} n{len(buckets.get(n, []))} {statistics.mean(buckets[n]) * 100:+.1f}%"
                        f" ({sum(1 for x in buckets[n] if x > 0) / len(buckets[n]) * 100:.0f}% plus)"
                        if buckets.get(n) else f"{n} n0" for _, n in LEVELS))
                self.log(f"PENNYSTOCK FG {tic} {hname} | " + " || ".join(cells))

        # Penny stocks: median return from the start of the month 3 and 12 months ahead (delisted missing at both ends)
        months = sorted(self.penny)
        for hname, hm in (("3mo", 3), ("12mo", 12)):
            cells = []
            for pname, y0, y1 in PERIODS:
                buckets = {}
                for m, d in enumerate(months):
                    if m + hm >= len(months) or not (y0 <= d.year <= y1):
                        continue
                    j = max((x for x in index if x <= d), default=None)
                    if j is None:
                        continue
                    a, b = self.penny[d], self.penny[months[m + hm]]
                    rr = [b[s] / a[s] - 1 for s in a if s in b and a[s] > 0 and b[s] / a[s] < 20]
                    if len(rr) >= 50:
                        buckets.setdefault(level(index[j]), []).append(statistics.median(rr))
                cells.append(pname + ": " + ", ".join(
                    f"{n} n{len(buckets.get(n, []))} {statistics.mean(buckets[n]) * 100:+.1f}%"
                    if buckets.get(n) else f"{n} n0" for _, n in LEVELS))
            self.log(f"PENNYSTOCK FG PENNIES {hname} | " + " || ".join(cells))
