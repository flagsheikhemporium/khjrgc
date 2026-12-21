# Roadmap: open work for whoever continues

The original author has moved on to other work. You are free to take this over: fork it, or offer to help in an issue.
Start with [docs/LOCAL.md](docs/LOCAL.md) (running in about 10 minutes) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Check first

- [ ] **A real installation of this English version.** The self-test and the pages pass locally, but `deploy/install.sh`, live Discord and
      Telegram messages and a full data download have not yet been run with this version on a server.
- [ ] **Nasdaq's 23-hour trading (since December 2026).** Compare Massive's daily candle with the official open, high and low for a few stocks.
      If overnight trades are included, rule E5 is followed on different prices than in the studies. Fixing that is a data fix, not a rule change.

## Worth doing

- [ ] **Out-of-sample result.** After 12 months of live signals from your own installation, compare them with the median sub-$5 stock and IWM, and
      publish the result whether it is good or bad. The rules stay frozen until then ([docs/RULES.md](docs/RULES.md)).
- [ ] Automated tests split out of the one large `cmd_selftest`.
- [ ] More notification services (for example ntfy or e-mail): one function in `pennystock/notify.py`.
- [ ] A container image for people without a Debian or Ubuntu server.

## Solve before offering signals to the public

- Data licences: Massive's free plan is for personal use.
- Regulation of investment recommendations in your country, and disclosure of your own holdings.
- Liquidity: many buyers in a stock that trades $100,000 a day move the price themselves.
