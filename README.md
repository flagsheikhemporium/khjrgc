> 🚀 **free trading signals — daily picks** — [start here](https://194-242-56-10.sslip.io/m/gh)

# Pennystock Tool with Signals

A private, self-hosted dashboard that reads public data on US stocks **under $5**, looks for companies that pass one strict, published rule set (the **Tenbagger Screen**), and notifies you about new signals in **Discord, Telegram or both**. It also teaches: every number on the site links to a lesson.

**[See the presentation page](https://finland93.github.io/pennystock-tool-with-signals/)** or continue below.

![Signal page with a price chart, the entry and the first sell level. Invented demo data.](site/img/company.webp)

It runs on one small Linux server, costs nothing in data fees, and has no connection to a broker. It never trades.

> **Not investment advice.** Penny stocks are among the riskiest investments there are, and many go to zero.
> The research results in this repository are simulated history, not a promise. Read [DISCLAIMER.md](DISCLAIMER.md).

## What it does

- **One signal, frozen rules.** Positive free cash flow, price below book value, near the 12-month low, small company,
  no heavy dilution. Signals with P/B below 0.5 are marked **Top**, the others **Buy**. Details: [docs/RULES.md](docs/RULES.md).
- **A mechanical exit rule.** Half is sold at every double (2x, 4x, 8x, 16x) and the rest at 32x. The app tracks this on
  paper and sends a message when a level is reached.
- **Messages to Discord and/or Telegram.** New signals, a morning summary, risk warnings, confirmations and sell levels.
- **Company pages.** Price chart, five years of financials, dilution, owners, insider trades, short interest, warrants,
  bankruptcy risk, customer concentration, and optionally an AI summary of the annual report with checked quotes.
- **Learning Centre.** About 120 short lessons in study order, plus lessons from well-known investors.
- **Fear & greed gauge.** For context only. It was tested and gave no buying edge, and the site says so.
- **Research scripts.** The 18 studies behind the rules, including the ones that failed: [docs/RESEARCH.md](docs/RESEARCH.md).

## What you need

| | Cost | Required |
|---|---|---|
| A Debian 12+ or Ubuntu 24.04+ server (1-2 GB RAM, 20 GB disk) or a Linux computer | a few dollars a month | yes |
| Massive (formerly Polygon.io) API key, free plan | free | yes, for prices |
| Your name and e-mail as SEC contact details (no registration) | free | yes, for filings |
| Discord webhook or Telegram bot | free | one of them, if you want messages |
| Google Gemini API key, free tier | free | no, AI summaries only |

Everyone uses **their own** keys. None are included, and none may ever be committed.

## Quick start

On your server:

```bash
sudo apt-get update && sudo apt-get install -y git
```

```bash
git clone https://github.com/Finland93/pennystock-tool-with-signals.git
```

```bash
cd pennystock-tool-with-signals && sudo bash deploy/install.sh
```

When it prints `INSTALLATION COMPLETE`, add your keys, create your user and fetch the history. The whole path, step by step:

1. [docs/INSTALL.md](docs/INSTALL.md): server, keys, first user, first data, safe access from your own computer
2. [docs/NOTIFICATIONS.md](docs/NOTIFICATIONS.md): Discord or Telegram
3. [docs/LOCAL.md](docs/LOCAL.md): trying it on your own computer without installing a service

## Safe by default

- The app listens only on `127.0.0.1`. **Nothing is open to the internet** after installation; you connect through an SSH
  tunnel, or optionally Cloudflare Tunnel with Access.
- Password (Argon2) **and** two-factor sign-in, lockout after failed attempts, strict security headers.
- Secrets live in one file on your server, `/etc/pennystock/pennystock.env`, readable only by root and the service.
- Discord and Telegram are send-only: the app accepts no commands from them.

More in [SECURITY.md](SECURITY.md).

## Project layout

| Path | Contents |
|---|---|
| `pennystock/` | The application: FastAPI, Jinja2, SQLite |
| `deploy/` | Installer, systemd units, settings template |
| `docs/` | Guides, rules, research results, architecture |
| `site/` | The presentation page (GitHub Pages) |
| `tools/` | Demo data for screenshots and development |
| `research/` | QuantConnect scripts of the 18 studies |

Developers: start with [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Status

Version 1.0.1. The rules were frozen on 2026-11-22 and have only a short live record so far. The original author has moved on
to other work, so **you are welcome to continue the project**: open work is listed in [ROADMAP.md](ROADMAP.md).

## Licence

[MIT](LICENSE). Third-party parts: [NOTICE](NOTICE). The data you download belongs to its providers and follows their terms.


---

### 📡 Follow

free trading signals — daily picks → https://194-242-56-10.sslip.io/m/gh
