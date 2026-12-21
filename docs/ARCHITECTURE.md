# Architecture

One Python package, one SQLite file, systemd timers. No message queue, no front-end build and no containers.

```
timers ──> pennystock.cli collect ──> collectors ──> SQLite ──> FastAPI + Jinja2 ──> browser
                                                       │
                                   tracks + signals ───┴──> notify ──> Discord / Telegram
```

## Modules

| Path | Contents |
|---|---|
| `main.py` | Routes. `_page()` gives every page its sidebar data |
| `cli.py` | `pennystock-cli` commands and the self-test (`cmd_selftest`), which the installer runs |
| `jobs.py` | Order of the daily run (`daily()`) and the history download (`backfill()`) |
| `tracks.py`, `signals.py`, `strategy.py`, `metrics.py` | The screen, signal follow-up, rule E5 and risk flags. **Frozen logic** |
| `collectors/` | One file per source |
| `notify.py` | Discord and Telegram. To add a service, write one `send_...` function and add it to `SERVICES` |
| `intel.py`, `biz.py`, `sec_bg.py`, `risk.py`, `ta.py` | Extra information for company and signal pages |
| `ai.py` | Gemini summaries of annual reports, open signals only; every quote is checked against the report |
| `mood.py` | Fear & greed gauge |
| `glossary.py`, `quotes.py` | Learning Centre texts |
| `auth.py`, `config.py`, `db.py` | Sign-in, settings, database schema and migrations |

## Schedule

| Unit | When | What |
|---|---|---|
| `pennystock.service` | always | The website on 127.0.0.1:8000 |
| `pennystock-daily.timer` | 06:00 UTC | Collect, calculate signals, send messages |
| `pennystock-ai.timer` | 4 times a day, Pacific time | AI summaries, if a Gemini key is set |
| `pennystock-backfill.service` | by hand, once | Two years of history |

## Outgoing connections

| Service | Purpose | What is sent |
|---|---|---|
| nasdaqtrader.com | List of stocks | nothing personal |
| api.massive.com | Daily prices, company descriptions | your API key |
| sec.gov, data.sec.gov, efts.sec.gov | Filings and financials | your SEC contact line |
| api.finra.org | Short interest | nothing personal |
| generativelanguage.googleapis.com | AI summary (optional) | your API key and public report text |
| discord.com, api.telegram.org | Messages (optional) | the messages |

In the browser, the company page can show a TradingView chart, which your browser loads from tradingview.com.

## Commands

`sudo pennystock-cli --help` lists everything. The most useful ones: `status`, `selftest`, `notify-test`, `collect daily`, `create-user`,
`reset-password`, `reset-totp`, `unlock`, `logout-all`, `log`, `k10-why TICKER YYYY-MM`.

## All settings

The template `deploy/pennystock.env.example` has the normal ones. Also read from the environment or the settings file, see `config.py`:
`PENNYSTOCK_COOKIE_SECURE` (0 only on your own computer), `PENNYSTOCK_GEMINI_MODEL`, `PENNYSTOCK_AI_DAILY_LIMIT`, and
`PENNYSTOCK_SCOPE_MAX_PRICE` (which companies are collected; it does not change the rules).

## Things to know

- Massive's free plan: 5 requests a minute, 2 years of history, and no data for the current day.
- Since December 2026 Nasdaq trades 23 hours a day. Whether the daily candle's open and high include the overnight session has not been checked.
- Gemini's free quota resets at midnight Pacific time, and each model has its own quota.


---

📡 daily picks: [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
