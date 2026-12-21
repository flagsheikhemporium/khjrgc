# Trying it on your own computer

For development or a first look. Needs Linux or macOS (on Windows use WSL) and Python 3.11 or newer.

```bash
git clone https://github.com/Finland93/pennystock-tool-with-signals.git && cd pennystock-tool-with-signals
```

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
```

Settings go into a file that git ignores:

```bash
mkdir -p data && cp deploy/pennystock.env.example data/local.env && chmod 600 data/local.env
```

Tell the app to use it. Run this again in every new terminal window:

```bash
export PENNYSTOCK_ENV_FILE=$PWD/data/local.env PENNYSTOCK_DATA_DIR=$PWD/data PENNYSTOCK_COOKIE_SECURE=0
```

```bash
python -m pennystock.cli init && python -m pennystock.cli selftest
```

A red data quality result is normal with an empty database; the last line must be `SELFTEST OK`. Create a user and start the site:

```bash
python -m pennystock.cli create-user me
```

```bash
uvicorn pennystock.main:app --host 127.0.0.1 --port 8000
```

Open http://localhost:8000. The pages are empty at first.

**With invented demo data** (no keys needed): stop the site with Ctrl+C, use a separate folder, fill it and start again:

```bash
mkdir -p data/demo && export PENNYSTOCK_DATA_DIR=$PWD/data/demo && python tools/demo_data.py && python -m pennystock.cli create-user me
```

```bash
uvicorn pennystock.main:app --host 127.0.0.1 --port 8000
```

**With real data:** go back with `export PENNYSTOCK_DATA_DIR=$PWD/data`. The pages stay empty until you add the keys of [INSTALL.md](INSTALL.md) step 4 to `data/local.env` and fetch data:

```bash
python -m pennystock.cli backfill --days 60
```

```bash
python -m pennystock.cli collect daily
```

Use `PENNYSTOCK_COOKIE_SECURE=0` only here. On a server it stays at its default. Signals need at least 6 months of price history,
so a 60-day test shows companies but no signals.


---

📡 daily picks: [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
