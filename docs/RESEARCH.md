# Research behind the rules

Eighteen studies on QuantConnect's free cloud: US stocks 2000-2025, delisted companies included, split-adjusted monthly prices, costs included.
The scripts are in [`research/`](../research).

**Read this first.** These are simulations. The rules were refined on the same history they are measured on, so the figures are
probably too good. The periods are few, results vary greatly between years, and real fills in thin stocks are worse. Figures are shown for
**2000-09 / 2010-20 / 2021-23**. The first two periods are 5-year results, the last only 24 months. That last period was bad: the
whole penny market fell, and the screen at best lost less.

## Main result

Entries 2000-2020, five-year follow-up, 3% costs (study 02):

| | All liquid stocks under $5 | Tenbagger Screen |
|---|---|---|
| Median 5-year return | -24% | +61% |
| Reached 10x | 3.5% | 7.1% |
| Fell over 90% | 14.8% | 3.6% |

Nearly all of the effect comes from positive free cash flow together with a P/B below 1. Being near the low adds nothing on its own.

## Studies one by one

| # | Question | Result |
|---|---|---|
| 01 | Is the data usable and free of survivorship bias? | Yes: companies delisted later are included |
| 02 | Can tenbaggers be recognised in advance? | Partly, see above |
| 03 | Which extra condition helps in both decades? | Only P/B below 0.5: median +213/+44% against +113/+39%. This became **Top**. A 6-month uptrend made results worse |
| 04 | Year by year? | Better than all sub-$5 stocks at 24 months in every entry year 2000-2024, but still **negative** in 2007, 2014, 2017, 2018 and 2021-2024. Best after crashes |
| 05 | Growth, profitability, market state? | Revenue growth over 37% hurt in all periods, so it was excluded. Requiring a positive ROE made results worse. Best when the penny market had fallen over 25% (shown, not used) |
| 06 | When to sell, which quality metrics? | The doubling ladder had the best balance (+110/+62/-2%). Trailing stops were worse in every period. Share growth over 10% hurt, so it was excluded. Classic "quality" filters did not help |
| 07 | A real portfolio with broker fees, $100,000? | +12.2% a year with $1,000 per buy, +15.3% with 1% per buy; worst drawdowns -44% and -58% |
| 08 | Each buy 10% of remaining cash? | All signals +14.9% a year (drawdown -58%), Top only +16.5% (-52%) |
| 09 | A protective floor after 2x or 4x? | Equal or worse per trade. 45-67% of floor sales later recovered above their peak level. Not used |
| 10 | More expensive stocks? | The screen beat its own price band in every band up to $50, but 10x moves become rare |
| 11 | Dollar by dollar, and adding $5-10? | $1-2 was the most consistent. Adding $5-10 did not help, so the limit stays at $5 |
| 12 | Technical analysis? | MACD and moving averages had no reliable effect. A volume spike was worse in all periods. Shown as information only |
| 13 | Does the app find the same companies as the study? | At first poorly: 47% of the app's finds were in the study, and 29% the other way. It exposed data errors that were then fixed |
| 14 | Does the app's own FCF calculation work? | Yes: +104/+65/-1% against +48/+19/-50% for all sub-$5 stocks; Top +175/+96/+21% |
| 15 | How often is each sell level reached? | Table below |
| 16 | Can bankruptcy be predicted inside the screen? | Only liabilities over 80% of assets was a consistent warning: 5.0/3.0/12.5% died within 24 months against 4.3/1.6/7.0%. It is shown, not used |
| 17 | What happens with a $1,000 account? | A script for exploring this; no conclusion is recorded. Few holdings means the outcome is mostly luck |
| 18 | Does fear & greed predict returns? | **Failed** its criteria, set in advance. Table below |

### Study 15: share of signals that reached a level (2000-09 / 2010-20)

| Level | Top, within 5 years |
|---|---|
| 2x | 75% / 67% |
| 4x | 53% / 31% |
| 8x | 26% / 12% |
| 32x | about 2% |

For entries in 2021-23, 30% of Top and 15% of Buy signals doubled within two years.

### Study 18: S&P 500 fund, average return over the next 12 months

| Period | After extreme fear | After extreme greed |
|---|---|---|
| 2000-09 | +0.6% | +9.2% |
| 2010-19 | +14.7% | +14.2% |
| 2020-25 | +12.6% | +25.2% |

Fear would have had to win in all three periods. There were too few observations for penny stocks. The gauge stays as a mood gauge with no tested edge.

## Running a study yourself

1. Create a free account at quantconnect.com, then a new Python algorithm.
2. Replace the contents of `main.py` with one script from `research/`.
3. Press *Backtest*. Runs take from minutes to over an hour on the free plan.
4. Read the rows that begin with `PENNYSTOCK` in the *Logs* tab.

QuantConnect's terms do not allow exporting its data. The scripts print summary figures only; please keep it that way.
Study 13 also needs the output of `sudo pennystock-cli k10-history`; the instructions are at the top of the file.

Good next steps for new research: an honest out-of-sample check once 12 months of live signals exist, realistic fills in thin stocks,
and markets outside the US. Write the pass criteria before you run.


---

📡 daily picks: [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
