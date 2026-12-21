# The frozen rules

**Version K10-2026-11-22, frozen on 22 November 2026.** Implemented in `pennystock/tracks.py`.

The rules stay as they are for at least 12-24 months. They are not changed because of anything else that can be found in the 25-year
history: that data has already been used to choose them, and more tuning would be overfitting. The only real test is what happens
after the freeze. A change is allowed only if

1. there is a clear error (the code does something other than what is written here), or
2. there are at least 12 months of live data and the change is based on them.

Every change is logged below with its date and reason, and a rule change gets a new version.

## Signal: the Tenbagger Screen (all conditions must hold)

| Condition | Limit |
|---|---|
| Price | below $5 |
| Daily dollar volume (20-day average) | at least $100,000 |
| Free cash flow, 12 months | above 0 (operating cash flow minus capital expenditure) |
| P/B | above 0 and below 1 |
| Market cap | below $500M |
| Distance from the 12-month low | at most 25% above (closes at the start of each month, at least 6 months of history) |
| Revenue growth | at most +37% a year (unknown is allowed) |
| Dilution | share count growth at most 10% a year |
| Red flags | no recent share offering and no late report |
| Data check | fresh statements, share count under 400 days old (550 for 20-F/40-F filers), share count change -50...+100%, FCF at most the market cap, P/B at least 0.1 |
| Same company | at most once in 365 days |

**Top** = P/B below 0.5. The others are **Buy** signals. "Tenbagger Screen" is a name, not a forecast: in the study about 7% of the
companies reached 10x within five years.

## Selling: rule E5

Half of what is left is sold at 2x, 4x, 8x and 16x the entry price, and everything that remains at 32x. There is no stop loss, time
limit or protective floor. A new risk flag on an open signal only sends a warning. The app follows this on paper; it never trades.

Most signals never reach the higher levels, and some lose everything. How often each level was reached: [RESEARCH.md](RESEARCH.md).

## Extra information never affects a signal

Market state, technicals, SEC background, owners, short interest, warrants, dilution threat, bankruptcy risk, AI summaries and the
fear & greed gauge are for your own judgement only.

## Follow-up

Every signal is followed each morning and compared with the median sub-$5 stock over the same days and with the small-cap fund IWM.
A reset always archives, so history is kept.

## Change log

| Date | Change | Reason |
|---|---|---|
| 2026-11-22 | Rules frozen | Studies 01-12 complete |
| 2026-11-22 | Data fix, no rule change: capitalised software and intangibles are subtracted from cash flow; IFRS companies' USD figures are read; fallback tags for share count and equity; share count age limit 550 days for annual filers | Study 13 showed that the app calculated the same conditions from different data |
| 2026-11-22 | Validation, no change: the app's way of calculating FCF was tested on 25 years | Study 14: it beat the benchmark in all three periods |
| 2026-11-25 | Extra information, no rule change: large owners, planned sales, short interest, customers, industry comparison, calendar, AI summary | Not tested, so it does not affect signals |
| 2026-11-26 | Extra information, no rule change: warrants, dilution threat, "Study these first" list | Not tested, so it does not affect signals |
| 2026-12-03 | Extra information, no rule change: fear & greed gauge, investor lessons | Study 18: the gauge **failed** its pass criteria, so it stays a mood gauge |
| 2026-12-16 | Published in English as version 1.0.0, no rule change | Translation, Telegram support |
