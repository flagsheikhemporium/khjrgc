# Contributing

Forks and pull requests are welcome. The project has a few principles that keep it honest; please keep them or state clearly in
your fork that you changed them.

1. **No secrets in the repository.** Check `git diff --staged` before every commit.
2. **The signal rules are frozen** ([docs/RULES.md](docs/RULES.md)). They change only for a clear bug or after at least 12 months
   of live data, and every change is logged there with its reason.
3. **Extra information never affects signals.** Technicals, owners, short interest, AI and the fear & greed gauge are shown, not used.
4. **Decide before you test.** Write the pass criteria of a study at the top of its file before running it, do not tune them
   afterwards, and publish failures too.
5. **Free data only, no broker connection, no automatic trading.**
6. **AI output never goes into notifications.**

## Before a pull request

Set up as in [docs/LOCAL.md](docs/LOCAL.md), then:

```bash
python -m compileall -q pennystock research && python -m pennystock.cli selftest
```

The last line must be `SELFTEST OK`. Add a check to `cmd_selftest` in `pennystock/cli.py` for every new feature and render new
pages there. Raise `__version__` in `pennystock/__init__.py` when behaviour changes.

Style notes: the Content Security Policy forbids `style=` attributes in templates, so use classes or SVG attributes. In Jinja, avoid
dictionary keys named `items`, `keys`, `values` or `get`. Write numbers with the helpers in `pennystock/fmt.py`.


---

📡 daily picks: [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
