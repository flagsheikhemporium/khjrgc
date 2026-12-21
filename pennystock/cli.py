# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Maintenance commands. Run on the server with: sudo pennystock-cli <command>"""

import argparse
import json
import getpass
import sys

import pyotp
import qrcode

from . import auth, config
from .db import db, init_db

MIN_PASSWORD_LENGTH = 16


def _prompt_password() -> str:
    while True:
        first = getpass.getpass(f"New password (at least {MIN_PASSWORD_LENGTH} characters): ")
        if len(first) < MIN_PASSWORD_LENGTH:
            print("Too short, try again.")
            continue
        second = getpass.getpass("Same password again: ")
        if first != second:
            print("The passwords do not match, try again.")
            continue
        return first


def _setup_totp(username: str):
    secret = auth.new_totp_secret()
    uri = pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name="Pennystock Tool")
    print()
    print("Scan this QR code with the authenticator app on your phone:")
    print()
    qr = qrcode.QRCode(border=2)
    qr.add_data(uri)
    qr.make(fit=True)
    qr.print_ascii(invert=True)
    print()
    print("If the QR code does not scan, add the key to the app by hand:")
    print(f"  Account: Pennystock Tool ({username})")
    print(f"  Key: {secret}")
    print()
    for _ in range(3):
        code = input("Type the 6-digit code shown by the app: ")
        step = auth.check_totp(secret, code, 0)
        if step:
            return secret, step
        print("The code is not valid. Wait for a new code and try again.")
    sys.exit("2FA verification failed. Nothing was saved.")


def cmd_init(_args) -> None:
    init_db()
    print(f"Database ready: {config.DB_PATH}")


def cmd_create_user(args) -> None:
    init_db()
    username = args.username.strip()
    if not username or len(username) > 64:
        sys.exit("The username must be 1–64 characters.")
    with db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            sys.exit(f"User {username} already exists.")
    password = _prompt_password()
    secret, step = _setup_totp(username)
    with db() as conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, totp_secret, totp_last_step, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (username, auth.hash_password(password), secret, step, auth.now()),
        )
    auth.audit("user-created", f"user={username}")
    print(f"\nDone. User {username} created and 2FA is on.")


def _require_user(conn, username: str):
    row = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    if row is None:
        sys.exit(f"User {username} does not exist.")
    return row["id"]


def cmd_reset_password(args) -> None:
    init_db()
    with db() as conn:
        user_id = _require_user(conn, args.username)
    password = _prompt_password()
    with db() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, failed_count = 0, locked_until = 0 WHERE id = ?",
            (auth.hash_password(password), user_id),
        )
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    auth.audit("password-reset", f"user={args.username}")
    print("Password changed and all sessions signed out.")


def cmd_reset_totp(args) -> None:
    init_db()
    with db() as conn:
        user_id = _require_user(conn, args.username)
    secret, step = _setup_totp(args.username)
    with db() as conn:
        conn.execute(
            "UPDATE users SET totp_secret = ?, totp_last_step = ?, failed_count = 0, locked_until = 0 WHERE id = ?",
            (secret, step, user_id),
        )
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    auth.audit("totp-reset", f"user={args.username}")
    print("2FA changed and all sessions signed out. Remove the old Pennystock Tool account from your authenticator app.")


def cmd_unlock(args) -> None:
    init_db()
    with db() as conn:
        user_id = _require_user(conn, args.username)
        conn.execute("UPDATE users SET failed_count = 0, locked_until = 0 WHERE id = ?", (user_id,))
        conn.execute("DELETE FROM login_attempts WHERE success = 0")
    print("Lock removed.")


def cmd_logout_all(_args) -> None:
    init_db()
    count = auth.delete_all_sessions()
    print(f"Signed out {count} sessions.")


def cmd_log(args) -> None:
    init_db()
    with db() as conn:
        rows = conn.execute(
            "SELECT datetime(at, 'unixepoch') AS t, event, detail FROM audit_log ORDER BY id DESC LIMIT ?",
            (args.count,),
        ).fetchall()
    for row in reversed(rows):
        print(f"{row['t']} UTC  {row['event']:<15} {row['detail'] or ''}")


def cmd_selftest(_args) -> None:
    init_db()
    hashed = auth.hash_password("test-password-1234567890")
    assert auth.verify_password(hashed, "test-password-1234567890")
    assert not auth.verify_password(hashed, "wrong")
    secret = auth.new_totp_secret()
    code = pyotp.TOTP(secret).now()
    step = auth.check_totp(secret, code, 0)
    assert step, "TOTP did not accept a valid code"
    assert auth.check_totp(secret, code, step) is None, "TOTP accepted the same code twice"
    assert auth.check_totp(secret, "abc", 0) is None
    with db() as conn:
        conn.execute("SELECT COUNT(*) FROM users").fetchone()

    # Collector parsers with test data (no network)
    from .collectors import form4, sec_filings
    master = (
        "Description: test\n\nCIK|Company Name|Form Type|Date Filed|Filename\n"
        "--------------------------------------------------------------------------------\n"
        "1234567|Example Corp|4|20261120|edgar/data/1234567/0001234567-26-000001.txt\n"
    )
    rows = sec_filings._parse_master(master)
    assert rows == [(1234567, "Example Corp", "4", "2026-11-20",
                     "edgar/data/1234567/0001234567-26-000001.txt", "0001234567-26-000001")], rows
    xml = (
        "<ownershipDocument><issuer><issuerCik>0001234567</issuerCik></issuer>"
        "<reportingOwner><reportingOwnerId><rptOwnerCik>0007654321</rptOwnerCik>"
        "<rptOwnerName>Doe John</rptOwnerName></reportingOwnerId><reportingOwnerRelationship>"
        "<isDirector>1</isDirector><isOfficer>true</isOfficer><officerTitle>CEO</officerTitle>"
        "</reportingOwnerRelationship></reportingOwner><nonDerivativeTable><nonDerivativeTransaction>"
        "<securityTitle><value>Common Stock</value></securityTitle>"
        "<transactionDate><value>2026-11-18</value></transactionDate>"
        "<transactionCoding><transactionCode>P</transactionCode></transactionCoding>"
        "<transactionAmounts><transactionShares><value>10000</value></transactionShares>"
        "<transactionPricePerShare><value>0.65</value></transactionPricePerShare>"
        "<transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>"
        "</transactionAmounts><postTransactionAmounts><sharesOwnedFollowingTransaction>"
        "<value>250000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>"
        "</nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"
    )
    issuer, trades = form4.parse_ownership_xml(xml)
    assert issuer == 1234567 and len(trades) == 1
    t = trades[0]
    assert (t["tx_code"], t["shares"], t["price"], t["is_officer"], t["owner_cik"]) == ("P", 10000.0, 0.65, 1, 7654321), t

    # Pages that require sign-in are rendered with real data (queries + templates)
    from . import glossary, jobs, queries
    from . import mood as mood_mod, quotes as quotes_mod
    from .main import templates, _learn_ctx
    _lg, _lp, _lm = _learn_ctx()
    # Learning Centre subpages: every topic on the study path, old anchors in the map
    assert _lg[0]["id"] == "signal" and len(_lg) == len(glossary.GROUPS) and _lm["fcf"] in [g["id"] for g in _lg]
    assert _lm["investor-lessons"] == "lessons" and all(_lm[t["id"]] == g["id"] for g in _lg for t in g["terms"])
    base_ctx = {"username": "selftest", "csrf": "x", "scope_max": config.SCOPE_MAX_PRICE, "watched_ciks": set()}
    buys = queries.insider_buys(days=365, limit=50)
    companies = queries.companies_with_buys(buys)
    pages = {
        "home.html": {"active": "home", "o": queries.overview(), "buys_count": len(buys),
                      "companies": companies[:8], "company_count": len(companies),
                      "cluster_count": sum(1 for c in companies if c["cluster"]),
                      "candidates": [], "movers": [], "wl": {"avg": None, "up": 0, "down": 0}, "validated": False,
                      "exit_rule": "A"},
        "insiders.html": {"active": "insiders", "buys": buys, "days": 30, "companies": companies,
                          "buys_total": len(buys), "company_total": len(companies), "cluster_total": 0, "value_total": 0.0},
        "learn.html": {"active": "learn", "groups": _lg, "path_text": _lp, "learn_map": _lm,
                       "n_terms": sum(len(g["terms"]) for g in _lg), "n_quotes": len(quotes_mod.QUOTES)},
        "learn_group.html": {"active": "learn", "groups": _lg, "g": _lg[1], "path_text": _lp, "prev": _lg[0],
                             "next": _lg[2]},
        "learn_lessons.html": {"active": "lessons", "groups": _lg, "lessons": quotes_mod.all_by_theme(),
                            "investors": quotes_mod.INVESTORS},
        "system.html": {"active": "system", "s": jobs.status(), "collectors": queries.COLLECTORS},
    }
    # Fear & greed index: scoring uses past data only
    import datetime as _dt
    assert mood_mod.level(10) == ("extreme_fear", "Extreme fear") and mood_mod.level(50)[0] == "neutral"
    assert mood_mod.level(80)[0] == "extreme_greed" and mood_mod.level(100)[0] == "extreme_greed" and mood_mod.level(24.9)[0] == "extreme_fear"
    assert mood_mod.percentile([1, 2, 3, 4], 4) == 87.5, mood_mod.percentile([1, 2, 3, 4], 4)
    _dates = ["d%03d" % i for i in range(100)]
    _raw = {d: float(i) for i, d in enumerate(_dates)}          # rising series: every day is a new high
    _sc = mood_mod.score_series(_dates, _raw, False)
    assert "d059" not in _sc and _sc["d060"] > 99 and _sc["d099"] > 99, "rising series = greed, no score under 60 days"
    _sci = mood_mod.score_series(_dates, _raw, True)
    assert _sci["d099"] < 1, "inverted gauge"
    _raw2 = dict(_raw, d099=-5.0)                                 # the future must not change past scores
    assert mood_mod.score_series(_dates, _raw2, False)["d080"] == _sc["d080"]
    assert mood_mod.combine({"a": 10, "b": 20, "c": 30, "d": 40, "e": None}) == 25.0
    assert mood_mod.combine({"a": 10, "b": 20, "c": None}) is None, "too few gauges"
    _g0, _g100 = mood_mod.gauge_angle(0), mood_mod.gauge_angle(100)
    assert _g0["x"] == 45.0 and _g0["y"] == 150.0 and _g100["x"] == 255.0, (_g0, _g100)
    for _lv, _keys in quotes_mod.BY_LEVEL.items():
        for _k in _keys:
            quotes_mod._q(_k)
    assert all(q[1] in quotes_mod.INVESTORS and q[3] in quotes_mod.THEMES for q in quotes_mod.QUOTES)
    assert len({q[0] for q in quotes_mod.QUOTES}) == len(quotes_mod.QUOTES), "lesson keys are unique"
    assert quotes_mod.for_level("fear")["who"] and quotes_mod.of_day(theme="patience")["theme"] == "patience"
    # Market breadth and 52-week highs in memory: 300 days, stock A rises (highs), B falls (lows)
    import sqlite3 as _sqm
    _mm = _sqm.connect(":memory:")
    _mm.executescript("CREATE TABLE prices_daily (ticker TEXT, date TEXT, o REAL, h REAL, l REAL, c REAL, v REAL);"
                      "CREATE TABLE securities (ticker TEXT, is_common INTEGER);"
                      "INSERT INTO securities VALUES ('A', 1), ('B', 1), ('ETF', 0);")
    for _i in range(300):
        _d = (_dt.date(2025, 1, 1) + _dt.timedelta(days=_i)).isoformat()
        _mm.execute("INSERT INTO prices_daily VALUES ('A', ?, 1, 1, 1, ?, 1e6)", (_d, 10 + _i * 0.1))
        _mm.execute("INSERT INTO prices_daily VALUES ('B', ?, 1, 1, 1, ?, 1e6)", (_d, 50 - _i * 0.1))
        _mm.execute("INSERT INTO prices_daily VALUES ('ETF', ?, 1, 1, 1, ?, 1e6)", (_d, 10 + _i * 0.1))
    _mp = mood_mod._market_parts(_mm)
    _last = max(_mp["breadth"])
    assert abs(_mp["breadth"][_last] - (10 + 299 * 0.1) / ((10 + 299 * 0.1) + (50 - 299 * 0.1)) * 1.0) < 0.2, _mp["breadth"][_last]
    # Last 10 days: A made 10 highs and B 10 lows -> (10 - 10) / 20 = 0. On day 256 only 5 + 5 < 20: no value.
    assert _mp["strength"][_last] == 0.0, _mp["strength"][_last]
    assert _mp["strength"].get((_dt.date(2025, 1, 1) + _dt.timedelta(days=255)).isoformat()) is None
    _mm.close()

    # Metrics calculation with test data
    from . import metrics
    import datetime as _dt
    rows = [
        {"start": "2025-01-01", "end": "2025-12-31", "val": -12.0, "filed": "2026-02-20"},
        {"start": "2025-01-01", "end": "2025-09-30", "val": -10.0, "filed": "2025-11-10"},
        {"start": "2026-01-01", "end": "2026-09-30", "val": -9.0, "filed": "2026-11-10"},
    ]
    value, end = metrics.ttm(rows)
    assert value == -11.0 and end == _dt.date(2026, 9, 30), (value, end)
    series = metrics.share_series([
        {"accn": "a", "end": "2025-11-01", "val": 100.0},
        {"accn": "a", "end": "2025-11-01", "val": 20.0},
        {"accn": "b", "end": "2026-11-01", "val": 150.0},
    ])
    assert series == [(_dt.date(2025, 11, 1), 120.0), (_dt.date(2026, 11, 1), 150.0)], series
    # Weighted share count: the quarter (90 days) beats the 9-month figure of the same date, not summed
    ws = metrics.wavg_series([
        {"start": "2026-07-01", "end": "2026-09-30", "val": 100.0, "filed": "2026-11-05"},
        {"start": "2026-01-01", "end": "2026-09-30", "val": 90.0, "filed": "2026-11-05"},
    ])
    assert ws == [(_dt.date(2026, 9, 30), 100.0)], ws

    company_list = queries.companies_list("all", "clean", 1)
    pages["companies.html"] = {"active": "companies", "data": company_list, "view": "all", "sort": "clean", "page": 1}
    with db() as conn:
        sample = conn.execute("SELECT cik FROM company_metrics ORDER BY red_flags DESC LIMIT 1").fetchone() \
            or conn.execute("SELECT issuer_cik FROM insider_trades LIMIT 1").fetchone()
    from . import factors, signals as sig_mod, strategy, views
    from . import tracks as tracks_mod
    labels ={"event_label": strategy.EVENT_LABEL, "kind_label": strategy.KIND_LABEL}
    if sample:
        detail = queries.company_detail(sample[0])
        if detail:
            pages["company.html"] = {"active": "companies", "d": detail, "sigs": [], "sel": None, **labels}
            json.dumps(views.chart_data(sample[0]))
    pages["notfound.html"] = {"active": "companies"}

    # Factors and trade simulation with a synthetic price series
    days = [(_dt.date(2026, 1, 1) + _dt.timedelta(days=i)).isoformat() for i in range(80)]
    rows_p = []
    for i, d in enumerate(days):
        c = 1.0 if i < 40 else 1.0 + (i - 39) * 0.06   # flat, then rising
        rows_p.append((d, c, c * 1.02, c * 0.98, c, 1_000_000.0))
    ps = factors.PriceSeries("TEST", rows_p)
    tech = factors.technicals(ps, 39)
    assert tech["close"] == 1.0 and tech["adv20"] > 0 and tech["spread"] is not None
    sim = strategy.simulate(ps, days[39], 0.30, 0.01, days[-1], "immediate")
    assert sim["status"] == "closed" and sim["exit_reason"] == "t2", sim
    assert abs(sim["ret_gross"] - (0.5 * 2.0 + 0.5 * 3.0 - 1)) < 0.08, sim["ret_gross"]
    flat = factors.PriceSeries("FLAT", [(d, 1.0, 1.0, 0.6 if i == 50 else 1.0, 1.0, 1e6) for i, d in enumerate(days)])
    sim2 = strategy.simulate(flat, days[39], 0.30, 0.01, days[-1], "immediate")
    assert sim2["exit_reason"] == "stop" and abs(sim2["ret_gross"] + 0.30) < 1e-9, sim2
    assert strategy.grade(80) == "A" and strategy.grade(60) == "B"
    # Sell rule C: no stop (the dip on day 50 triggers nothing), sold after 63 trading days
    sim3 = strategy.simulate(flat, days[0], None, 0.01, days[-1], "immediate", rule="C")
    assert sim3["exit_reason"] == "time" and sim3["days"] == 63, sim3
    sim4 = strategy.simulate(flat, days[0], None, 0.01, days[-1], "immediate", hold=20, rule="C")
    assert sim4["exit_reason"] == "time" and sim4["days"] == 20, sim4
    assert strategy.active_exit() in strategy.EXITS
    lv = strategy.levels(1.0, {"atr20_pct": 0.05, "spread": 0.01}, "C")
    assert lv["stop"] is None and lv["t1"] is None and lv["hold"] == 63
    # Sell rule E: half is sold at a double, the rest is held without a stop (even through a crash)
    def _c(i):
        return 1.0 if i <= 1 else (1 + 1.5 * (i - 1) / 19 if i <= 20 else 2.5 - 2.0 * (i - 20) / 40)
    up_down = factors.PriceSeries("UPDN", [(d, _c(i), _c(i) * 1.02, _c(i) * 0.98, _c(i), 1e6) for i, d in enumerate(days)])
    sim5 = strategy.simulate(up_down, days[0], None, 0.01, days[-1], "immediate", hold=60, rule="E")
    assert sim5["t1_hit"] and sim5["exit_reason"] == "time" and abs(sim5["ret_gross"] - 0.26) < 0.02, sim5
    # E without a time limit: stays open in live tracking, valued at the measuring point in a backtest
    sim6 = strategy.simulate(up_down, days[0], None, 0.01, days[-1], "immediate", rule="E")
    assert sim6["status"] == "open" and any(k == "double" for _d, k, _p in sim6["events"]), sim6["status"]
    sim7 = strategy.simulate(up_down, days[0], None, 0.01, days[-1], "immediate", rule="E", horizon=60)
    assert sim7["exit_reason"] == "horizon" and abs(sim7["ret_gross"] - 0.26) < 0.02, sim7
    # Ladder: 1 -> 9 steadily, half is sold at 2x, 4x and 8x
    ladder_ps = factors.PriceSeries("LAD", [(d, 1 + 8 * i / 79, (1 + 8 * i / 79) * 1.001, (1 + 8 * i / 79) * 0.999,
                                             1 + 8 * i / 79, 1e6) for i, d in enumerate(days)])
    sim8 = strategy.simulate(ladder_ps, days[0], None, 0.0, days[-1], "immediate", rule="E")
    assert sum(1 for _d, k, _p in sim8["events"] if k == "double") == 3, sim8["events"]
    assert strategy.levels(1.0, {}, "E")["hold"] is None and strategy.levels(1.0, {}, "E")["t1"] == 2.0
    # 1 -> 60: bought at the open of day two (~1.75), half is sold at 2x, 4x, 8x and 16x, the rest
    # at 32x, and the trade closes
    moon = factors.PriceSeries("MOON", [(d, 1 + 59 * i / 79, (1 + 59 * i / 79) * 1.001, (1 + 59 * i / 79) * 0.999,
                                         1 + 59 * i / 79, 1e6) for i, d in enumerate(days)])
    sim9 = strategy.simulate(moon, days[0], None, 0.0, days[-1], "immediate", rule="E")
    assert sim9["status"] == "closed" and sim9["exit_reason"] == "ladder_done", sim9["exit_reason"]
    assert sum(1 for _d, k, _p in sim9["events"] if k == "double") == 4, sim9["events"]
    # Value: 0.5*2 + 0.25*4 + 0.125*8 + 0.0625*16 + 0.0625*32 = 6 -> gross +500% (+ daily overshoot ~+32%)
    assert 5.0 <= sim9["ret_gross"] < 5.6, sim9["ret_gross"]

    pages["signals.html"] = {"active": "signals", "sl": views.signal_list("all"), "status": "all",
                             "status_label": sig_mod.STATUS_LABEL, "exit_label": strategy.EXIT_LABEL}
    with db() as conn:
        srow = conn.execute("SELECT id, cik FROM signals ORDER BY id DESC LIMIT 1").fetchone()
    if srow:
        sigs = views.company_signals(srow["cik"])
        assert "sec" in sigs[0] and "biz" in sigs[0] and isinstance(sigs[0]["biz"].get("notes"), list), sigs[0].get("biz")
        d2 = queries.company_detail(srow["cik"]) or {"m": None, "info": {}, "filings": [], "trades": [],
                                                    "cik": srow["cik"], "edgar_url": "", "profile": {}, "website": None, "research": [], "ticker": None}
        pages["company.html"] = {"active": "companies", "d": d2, "sigs": sigs, "sel": sigs[0], **labels}
        # Overview without a signal: the same analyses with today's data
        ov = views.company_now(srow["cik"])
        assert ov["mode"] == "now" and "sec" in ov and "biz" in ov, ov
        html = templates.env.get_template("company.html").render({
            **base_ctx, "active": "companies", "d": d2, "sigs": sigs, "sel": None, "ov": ov, "is_watched": False, **labels})
        assert "</html>" in html and "Business analysis" in html, "company overview"
        sig_mod.signal_embeds(srow["id"])

    # Filtering, sorting, search and watchlist: every sort key and filter is tried
    from . import filters, fmt
    assert fmt.usd(45_000) == "$45,000" and fmt.usd(1_234_567) == "$1.2M" and fmt.usd(3.4e9) == "$3.4B"
    assert filters.qs({"a": 1, "b": 0}, c="x", a=None) == "?c=x"
    assert metrics.form_name("4").startswith("Insider trade") and metrics.form_name("SCHEDULE 13G/A").endswith("amendment")
    assert metrics.form_name("XYZ") == ""
    ins = None
    for key in filters.INSIDER_SORTS:
        ins = filters.insiders(30, "all", False, False, False, "0", key, "desc")
    filters.insiders(365, "1to5", True, True, True, "100k", "value", "asc")
    for key in filters.COMPANY_SORTS:
        comp = filters.companies("all", "all", "", False, "", key, "asc", 1)
    comp = filters.companies("clean", "u1", "a", True, "dilution", "mcap", "desc", 2)
    filters.search("a")
    filters.watchlist()
    ip = {"days": 30, "band": "all", "cluster": 0, "senior": 0, "clean": 0, "minval": "0", "sort": "date", "dir": "desc"}
    pages["insiders.html"] = {"active": "insiders", "params": ip, "days": 30, "buys": ins["buys"][:300],
                              "buys_total": len(ins["buys"]), "companies": ins["companies"][:150],
                              "company_total": len(ins["companies"]), "cluster_total": ins["cluster_total"],
                              "value_total": ins["value_total"], "bands": filters.BANDS, "min_values": filters.MIN_VALUES}
    cp = {"view": "clean", "sort": "mcap", "dir": "desc", "band": "u1", "q": "a", "insider": 1, "flag": "dilution"}
    pages["companies.html"] = {"active": "companies", "data": comp, "params": cp, "page": 2, "bands": filters.BANDS,
                               "views": filters.COMPANY_VIEWS,
                               "flag_options": [(k, v[1], v[0]) for k, v in metrics.FLAG_INFO.items()]}
    pages["signals.html"]["params"] = {"status": "all", "sort": "date", "dir": "desc", "track": "X"}
    pages["signals.html"]["archive"] = views.archive_list()
    pages["signals.html"]["tracks"] = tracks_mod.TRACKS
    for key in filters.GEM_SORTS:
        filters.gems("X", "all", "all", key, "asc")
    html = templates.env.get_template("gems.html").render({
        **base_ctx, "active": "gems", "g": filters.gems("X", "passed", "u1", "score", "desc"),
        "params": {"track": "X", "view": "passed", "band": "u1", "sort": "score", "dir": "desc"},
        "tracks": tracks_mod.TRACKS, "views": filters.GEM_VIEWS, "bands": filters.BANDS, "ti": tracks_mod.TRACKS["X"]})
    assert "</html>" in html, "gems X"
    for st in ("TOP", "BUY", "X"):
        html = templates.env.get_template("signals.html").render({
            **base_ctx, **pages["signals.html"], "sl": views.signal_list("all", st),
            "params": {"status": "all", "sort": "date", "dir": "desc", "track": st}})
        assert "</html>" in html and "Tenbagger Screen" in html, f"signals {st}"
    # Tenbagger Screen with real data for one company (read only)
    with db() as conn:
        ctx_t = tracks_mod.Context(conn)
        regime_now = factors.Regime(conn)
        cand = conn.execute("SELECT DISTINCT cik FROM facts WHERE concept = 'op_cf' LIMIT 1").fetchone()
        if cand:
            data_t = metrics.load_company(conn, cand[0])
            tk = tracks_mod.ticker_for(data_t)
            if tk:
                ps_t = factors.load_prices(conn, tk)
                ev_t = tracks_mod.evaluate_k10(conn, cand[0], _dt.date.today(), data_t, ps_t,
                                               regime_now.at(_dt.date.today().isoformat()), ctx_t)
                json.dumps(sig_mod._snapshot(ev_t), default=str)
                if ev_t["tech"] is not None:
                    assert "core" in ev_t["checks"], ev_t.get("checks")
                    sig_mod.levels_text(ev_t["levels"], ev_t["levels"]["hold"])
                    tracks_mod._row(ev_t, tk, "test", _dt.date.today().isoformat())
    print(f"  13D filings recognised: {len(ctx_t.events)}")
    # Tenbagger Screen: closes at the start of months and the low condition with a synthetic series
    mc = tracks_mod.month_closes(up_down, len(days) - 1)
    assert 2 <= len(mc) <= 4 and mc[0] == up_down.c[0], mc
    assert strategy.active_exit("X") == "E"
    with db() as conn:
        reg_t = factors.Regime(conn)
        if reg_t.days:
            m12 = reg_t.market12(reg_t.days[-1])
            print(f"  penny market 12 mo: {'–' if m12 is None else f'{m12 * 100:+.0f}%'}")
    # Revenue growth: 12 months vs the 12 months a year earlier
    rg_rows = [{"concept": "revenue", "tag": "Revenues", "start": s, "end": e, "val": v, "filed": f, "accn": "x"}
               for s, e, v, f in [("2024-01-01", "2024-12-31", 100.0, "2025-02-15"),
                                  ("2025-01-01", "2025-12-31", 150.0, "2026-02-15")]]
    m_rg = metrics.compute_one(None, 1, _dt.date(2026, 3, 1),
                               data={"facts": rg_rows, "filings": [], "text": [], "sec": None, "info": None,
                                     "last_ticker": None}, price={"close": 1.0, "date": "2026-03-01"})
    assert m_rg["revenue_growth"] is not None and abs(m_rg["revenue_growth"] - 0.5) < 1e-9, m_rg["revenue_growth"]
    pages["search.html"] = {"active": "", "q": "a", "results": filters.search("a")}
    pages["watchlist.html"] = {"active": "watchlist", "wl": filters.watchlist("change", "desc", ""),
                               "params": {"sort": "added", "dir": "desc", "tag": ""}, "tags": filters.WATCH_TAGS}
    wl_home = filters.watchlist("added", "desc")
    from . import ai as ai_home
    from . import intel as intel_home
    with db() as _hconn:
        focus_home = intel_home.focus_list(_hconn)   # with real data: "Research these first" must not crash
    pages["home.html"].update(candidates=filters.gems("X", "all", "all", "score", "desc")["rows"][:8],
                              movers=[r for r in wl_home["rows"] if r["change_pct"] is not None][:6], wl=wl_home,
                              validated=True, aiov=ai_home.overview(), focus=focus_home)
    if "company.html" in pages:
        pages["company.html"]["is_watched"] = False
        from . import intel as intel_c
        pages["company.html"]["intel"] = intel_c.company(pages["company.html"]["d"]["cik"])
    from . import intel as intel_page
    pages["calendar.html"] = {"active": "calendar", "cal": intel_page.calendar_page()}

    # Fear & greed: page and sidebar meter with test data, and with real data if calculated
    _md = {"date": "2026-12-02", "value": 18, "key": "extreme_fear", "label": "Extreme fear",
           "angle": mood_mod.gauge_angle(18), "n_days": 300, "mkt12": -0.31, "crash": True, "crash_limit": -0.25,
           "passed": 12, "chart": mood_mod.chart_points([("2026-%02d-15" % m, 10.0 + 7 * m) for m in range(1, 13)]),
           "history": [{"label": "Now", "date": "2026-12-02", "value": 18, "key": "extreme_fear", "name": "Extreme fear"}],
           "parts": [{"key": k, "name": n, "anchor": a, "expl": e, "score": 30.0, "raw": 0.1, "level": "fear",
                      "label": "Fear"} for k, n, _i, a, e in mood_mod.PARTS]}
    pages["mood.html"] = {"active": "mood", "md": _md, "quote": quotes_mod.for_level("extreme_fear"), "test": mood_mod.TEST}
    pages["home.html"]["lesson"] = quotes_mod.of_day()
    for name, ctx in pages.items():
        html = templates.env.get_template(name).render({**base_ctx, **ctx})
        assert "</html>" in html, name
    _mh = templates.env.get_template("mood.html").render({**base_ctx, **pages["mood.html"],
                                                          "mood_now": {"value": 18, "key": "extreme_fear", "label": "Extreme fear", "date": "2026-12-02"}})
    assert "Extreme fear" in _mh and "mood-mini" in _mh and "Seven gauges" in _mh, "mood render"
    assert "no buying edge" in _mh and "+25.2%" in _mh and not mood_mod.TEST["passed"], "study 18 on the page"
    assert "Patience" in templates.env.get_template("learn_lessons.html").render({**base_ctx, **pages["learn_lessons.html"]}), "lessons render"
    _lh = templates.env.get_template("learn.html").render({**base_ctx, **pages["learn.html"]})
    assert 'id="learn-map"' in _lh and '"fcf"' in _lh and "/learn/signal" in _lh, "learn overview"
    with db() as _mc:
        _real = _mc.execute("SELECT COUNT(*) FROM mood_daily").fetchone()[0]
    if _real:
        templates.env.get_template("mood.html").render({**base_ctx, "active": "mood", "md": mood_mod.page(),
                                                        "quote": quotes_mod.for_level("neutral")})

    # Notifications: building the report (nothing is sent) and address checks
    from . import notify
    import json as _json
    import time as _time
    content, embeds = notify.build_collection_report("daily", int(_time.time()) - 86400)
    assert embeds and len(embeds) <= 10 and all(len(e.get("fields", [])) <= 25 for e in embeds)
    assert notify.esc("a*b_c") == "a\\*b\\_c"
    assert notify._tg_html("_small_ a_b_c") == "<i>small</i> a_b_c"
    assert notify._ALLOWED.match("https://discord.com/api/webhooks/123/abc-DEF_1")
    assert not notify._ALLOWED.match("https://evil.example/api/webhooks/123/abc")
    # Channels: top/buy/sell use the signals channel when they have no webhook of their own
    for ch in ("top", "buy", "sell"):
        assert notify._url(ch) or not notify._url("signals"), ch
    assert set(notify.CHANNELS) == {"top", "buy", "sell", "signals", "system"}
    # Telegram: address checks, formatting, escaping, splitting. Nothing is sent: the network call is replaced.
    assert notify._TG_TOKEN.match("123456789:" + "A" * 35) and not notify._TG_TOKEN.match("123:short")
    assert notify._TG_CHAT.match("-1001234567890") and notify._TG_CHAT.match("@my_channel") and not notify._TG_CHAT.match("me")
    _th = notify._tg_html(f"**{notify.esc('A*B <Co> & _X_')}** [link](https://example.com/?a=1&b=2) *note*")
    assert _th == '<b>A*B &lt;Co&gt; &amp; _X_</b> <a href="https://example.com/?a=1&amp;b=2">link</a> <i>note</i>', _th
    _tm = notify._tg_messages("", [{"title": "T", "url": "https://example.com", "description": "\n".join(["**row** & more " * 8] * 90),
                                    "fields": [{"name": "F", "value": "v"}], "footer": {"text": "end"}}])
    assert len(_tm) > 1 and all(0 < len(m) <= notify.TG_LIMIT and m.count("<b>") == m.count("</b>") for m in _tm), "telegram split"
    assert all(len(m) <= notify.TG_LIMIT for m in notify._tg_messages(*notify.build_collection_report("daily", 0)))
    _saved = (notify._post, config.TELEGRAM_BOT_TOKEN, config.TELEGRAM_CHAT_ID, config.DISCORD_WEBHOOK_SIGNALS, config.TELEGRAM_CHAT_SELL)
    _sent = []
    try:
        notify._post = lambda req, service, channel, retry: _sent.append((service, _json.loads(req.data)))
        config.TELEGRAM_BOT_TOKEN, config.TELEGRAM_CHAT_ID = "123456789:" + "A" * 35, "42"
        config.TELEGRAM_CHAT_SELL, config.DISCORD_WEBHOOK_SIGNALS = "43", "https://discord.com/api/webhooks/123/abc"
        assert notify.send("signals", "hello") == ["discord", "telegram"]
        assert notify.send("sell", "hello") and _sent[-1][1]["chat_id"] == "43" and _sent[1][1]["chat_id"] == "42"
        assert _sent[-1][1]["parse_mode"] == "HTML" and _sent[0][1]["allowed_mentions"] == {"parse": []}
        config.DISCORD_WEBHOOK_SIGNALS, config.TELEGRAM_CHAT_SELL = "https://evil.example/x", ""
        try:
            notify.send("signals", "hello")
            raise AssertionError("a bad webhook address was accepted")
        except notify.NotifyError as e:
            assert _sent[-1][0] == "Telegram" and "evil" not in str(e) and "AAAA" not in str(e)
    finally:
        (notify._post, config.TELEGRAM_BOT_TOKEN, config.TELEGRAM_CHAT_ID, config.DISCORD_WEBHOOK_SIGNALS,
         config.TELEGRAM_CHAT_SELL) = _saved
    lad = sig_mod._ladder_text({"entry_low": 0.97, "entry_high": 1.05, "ref": 1.0, "rule": "E", "t1": 2.0}, None)
    lr = views.ladder_rows({"exit_rule": "E", "entry_price": 1.0, "ref_price": 1.0,
                            "events": [{"kind": "double", "date": "2026-01-05", "price": 2.0}]})
    assert len(lr) == 5 and lr[0]["date"] and not lr[1]["date"] and lr[4]["price"] == 32.0, lr
    from . import risk as risk_mod
    rk = risk_mod.analyze({"assets": 100.0, "liabilities": 90.0, "assets_current": 20.0, "liabilities_current": 40.0,
                           "retained_earnings": -50.0, "ebit_ttm": -5.0, "equity": 10.0, "net_income_ttm": -3.0}, 0.5)
    assert rk["level"] == "red" and len(rk["signs"]) == 3 and rk["z"] is not None and rk["z"] < 1.1, rk
    assert risk_mod.analyze({"assets": 100.0, "liabilities": 30.0}, 2.0)["level"] == "green"
    import sqlite3 as _sq
    # Company intelligence: parsers and calculations in memory, no network and no real database
    from .collectors import customers as cust_mod, ownership as own_mod, shorts as shorts_mod
    x13d = (b'<edgarSubmission xmlns="http://www.sec.gov/edgar/schedule13D"><formData><coverPageHeader>'
            b'<dateOfEvent>12/31/2025</dateOfEvent><issuerInfo><issuerCIK>0001566826</issuerCIK></issuerInfo>'
            b'</coverPageHeader><reportingPersons><reportingPersonInfo><reportingPersonName>Fund A</reportingPersonName>'
            b'<aggregateAmountOwned>50000.00</aggregateAmountOwned><percentOfClass>5.6</percentOfClass>'
            b'</reportingPersonInfo><reportingPersonInfo><reportingPersonName>Fund B</reportingPersonName>'
            b'<aggregateAmountOwned>90000</aggregateAmountOwned><percentOfClass>9.1</percentOfClass>'
            b'</reportingPersonInfo></reportingPersons><items1To7><item4><transactionPurpose>Board seats'
            b'</transactionPurpose></item4></items1To7></formData></edgarSubmission>')
    d13 = own_mod.parse_doc("13D", x13d)
    assert d13["filer"] == "Fund B" and d13["pct"] == 9.1 and d13["shares"] == 90000 and d13["event_date"] == "2025-12-31", d13
    assert d13["purpose"] == "Board seats" and own_mod._issuer_cik(x13d) == 1566826
    x13g = (b'<edgarSubmission xmlns="http://www.sec.gov/edgar/schedule13g"><formData><coverPageHeader>'
            b'<eventDateRequiresFilingThisStatement>09/28/2026</eventDateRequiresFilingThisStatement></coverPageHeader>'
            b'<coverPageHeaderReportingPersonDetails><reportingPersonName>Lin</reportingPersonName>'
            b'<reportingPersonBeneficiallyOwnedAggregateNumberOfShares>145393.00</reportingPersonBeneficiallyOwnedAggregateNumberOfShares>'
            b'<classPercent>14.8</classPercent></coverPageHeaderReportingPersonDetails></formData></edgarSubmission>')
    d13g = own_mod.parse_doc("13G", x13g)
    assert d13g["pct"] == 14.8 and d13g["shares"] == 145393 and d13g["purpose"] is None, d13g
    x144 = (b'<edgarSubmission xmlns="http://www.sec.gov/edgar/ownership"><formData><issuerInfo>'
            b'<nameOfPersonForWhoseAccountTheSecuritiesAreToBeSold>CEO X</nameOfPersonForWhoseAccountTheSecuritiesAreToBeSold>'
            b'<relationshipsToIssuer><relationshipToIssuer>Officer</relationshipToIssuer></relationshipsToIssuer></issuerInfo>'
            b'<securitiesInformation><noOfUnitsSold>20000</noOfUnitsSold><aggregateMarketValue>45000.50</aggregateMarketValue>'
            b'<approxSaleDate>10/02/2026</approxSaleDate></securitiesInformation></formData></edgarSubmission>')
    d144 = own_mod.parse_doc("144", x144)
    assert d144["filer"] == "CEO X" and d144["relation"] == "Officer" and d144["value"] == 45000.5 and d144["event_date"] == "2026-10-02", d144
    srows = shorts_mod.parse_csv('"symbolCode","currentShortPositionQuantity","previousShortPositionQuantity",'
                                 '"averageDailyVolumeQuantity","daysToCoverQuantity","settlementDate"\n'
                                 '"ABC","1000","800","500","2.0","2026-11-13"\n')
    assert srows == [("ABC", "2026-11-13", 1000.0, 800.0, 500.0, 2.0)], srows
    ctext = cust_mod.html_to_text("<p>Sales to Walmart accounted for 38% of net sales in 2025.</p><p>The interest rate was 5%.</p>")
    cbest, csents = cust_mod.extract(ctext)
    assert cbest == 38.0 and len(csents) == 1 and "Walmart" in csents[0], (cbest, csents)
    from . import intel
    im = _sq.connect(":memory:")
    im.row_factory = _sq.Row
    im.executescript(
        "CREATE TABLE sub_filings (accession TEXT, cik INTEGER, form TEXT, filed TEXT, report_date TEXT, items TEXT, primary_doc TEXT);"
        "CREATE TABLE company_metrics (cik INTEGER, ticker TEXT, name TEXT, active INTEGER, market_cap REAL, pb REAL, "
        "fcf_ttm REAL, revenue_ttm REAL, ebit_ttm REAL, net_income_ttm REAL, assets REAL, liabilities REAL, "
        "assets_current REAL, liabilities_current REAL, revenue_growth REAL, dilution_pct REAL, shares REAL, last_close REAL);"
        "CREATE TABLE company_info (cik INTEGER, sic TEXT, sic_desc TEXT);"
        "CREATE TABLE track_screen (track TEXT, cik INTEGER, passed INTEGER);"
        "CREATE TABLE insider_trades (issuer_cik INTEGER, tx_code TEXT, tx_date TEXT);")
    tday = _dt.date(2026, 11, 25)
    im.execute("INSERT INTO sub_filings VALUES ('a1', 1, '10-Q', '2025-12-08', NULL, NULL, NULL)")
    im.execute("INSERT INTO sub_filings VALUES ('a2', 1, '10-K', '2025-03-20', NULL, NULL, NULL)")
    im.execute("INSERT INTO sub_filings VALUES ('a3', 1, '10-K', '2026-04-10', NULL, NULL, NULL)")
    cal = intel.calendar(im, 1, tday)
    assert [e["key"] for e in cal] == ["10q"] and cal[0]["date"] == _dt.date(2026, 12, 7), cal
    for i in range(10):
        im.execute("INSERT INTO company_metrics VALUES (?, ?, 'x', 1, ?, ?, ?, 100, 10, 5, 100, ?, 50, 25, 0.1, 1, 1e6, 1)",
                   (i + 1, f"T{i}", 1e7 * (i + 1), 0.2 + i * 0.1, 1e6, 40 + i))
        im.execute("INSERT INTO company_info VALUES (?, '6798', 'REIT')", (i + 1,))
    pe = intel.peers(im, 1, tday)
    pbi = next(x for x in pe["items"] if x["key"] == "pb")
    assert pe["n"] == 10 and pbi["better"] == 100 and pbi["below"] == 0, pe
    # Warrants: reading text and financial data, and the plain-language assessment
    from .collectors import warrants as warr_mod
    from . import fmt as fmt_mod
    wx = warr_mod.extract(
        "In March 2026, we issued warrants to purchase 4,200,000 shares of common stock at an exercise price of "
        "$3.00 per share. The warrants contain full ratchet anti-dilution protection. We adopted ASU 2017-11, "
        "which addresses down round features. The investors also received pre-funded warrants. Revenue grew.")
    assert wx["mentions"] == 3 and wx["terms"] == ["prefunded", "ratchet"] and wx["pairs"] == [[4200000.0, 3.0]], wx
    assert "full ratchet" in wx["sentences"][0] and "pre-funded" in wx["sentences"][1], wx["sentences"]
    assert warr_mod.extract("Under ASU 2017-11, a full ratchet feature in warrants is not a liability.")["terms"] == []
    assert warr_mod.extract("In 2024 warrants were exercised at an exercise price of $1.50.")["pairs"] == []
    # The abbreviation "Inc." does not end a sentence, filler words are allowed, a generic list is not a mention
    wfph = warr_mod.extract(
        "The Company had guarantees of $198.9 million. WarrantsIn February 2026, the Company issued warrants to certain "
        "affiliates of Blue Owl Capital Inc. (“Blue Owl”) to purchase up to 1,500,000 shares of the Company’s "
        "Class A common shares at an exercise price of $7.00 per share. Holders may exchange units (subject to "
        "adjustment in the event of share splits, distributions of shares, warrants or share rights). No cash "
        "consideration was received by the Company in exchange for the issuance of the warrants.")
    assert wfph["pairs"] == [[1500000.0, 7.0]] and wfph["mentions"] == 2 and len(wfph["sentences"]) == 2, wfph
    assert "Blue Owl" in wfph["sentences"][0] and wfph["sentences"][1].startswith("No cash"), wfph["sentences"]
    wf = warr_mod.parse_facts({"facts": {"us-gaap": {
        "ClassOfWarrantOrRightOutstanding": {"units": {"shares": [
            {"end": "2025-06-30", "val": 100, "form": "10-Q", "filed": "2025-08-01"},
            {"end": "2026-09-30", "val": 500000, "form": "10-Q", "filed": "2026-11-10"}]}},
        "ClassOfWarrantOrRightExercisePriceOfWarrantsOrRights1": {"units": {"USD/shares": [
            {"end": "2023-12-31", "val": 9.0, "form": "10-K", "filed": "2024-03-01"}]}}}}}, _dt.date(2026, 11, 26))
    assert wf == {"outstanding": 500000.0, "end": "2026-09-30"}, wf
    im.execute("CREATE TABLE warrant_notes (cik INTEGER, accession TEXT, form TEXT, filed TEXT, xbrl TEXT, "
               "mentions INTEGER, terms TEXT, pairs TEXT, sentences TEXT, fetched TEXT)")
    im.execute("INSERT INTO warrant_notes VALUES (1, 'w1', '10-Q', '2026-11-10', ?, 4, '[\"ratchet\"]', '[]', '[\"s\"]', 'x')",
               (json.dumps({"outstanding": 300000, "price": 2.5}),))
    im.execute("INSERT INTO warrant_notes VALUES (2, 'w2', '10-K', '2026-03-10', '{}', 0, '[]', '[]', '[]', 'x')")
    wi = intel.warrants(im, 1)
    wtxt = " ".join(t for _l, t in wi["lines"])
    assert wi["level"] == "🔴" and round(wi["pct"]) == 30 and wi["cash"] == 750000 and "2× and 4×" in wtxt, wi
    assert [l for l, _t in wi["lines"]][:2] == ["🔴", "🟡"], wi["lines"]
    wok = intel.warrants(im, 2)
    assert wok["level"] == "✅" and wok["count"] is None, wok
    # Convertible notes and ATM program from the report text
    wcv = warr_mod.extract_convertibles(
        "On May 1, 2026, the Company issued a convertible promissory note in the aggregate principal amount of "
        "$1,500,000. The note is convertible at a conversion price equal to 80% of the lowest trading price during "
        "the ten trading days prior to conversion. The Company also has $5.0 million principal amount of convertible "
        "senior notes with a conversion price of $4.25 per share. We adopted ASU 2020-06 for convertible notes.")
    assert wcv["mentions"] == 3 and wcv["variable"] and wcv["prices"] == [4.25] and wcv["principal"] == 5e6, wcv
    assert "80% of the lowest" in wcv["sentences"][0], wcv["sentences"]
    watm = warr_mod.extract_atm(
        "On June 1, 2025, we entered into an At The Market Offering Agreement with H.C. Wainwright & Co., LLC, "
        "pursuant to which we may sell shares of our common stock having an aggregate offering price of up to "
        "$25.0 million. As of September 30, 2026, approximately $18.2 million of shares remained available under "
        "the ATM program. Our product sales agreement with Walmart was renewed.")
    assert watm["mentions"] == 2 and watm["capacity"] == 25e6 and watm["remaining"] == 18.2e6, watm
    # Share offerings from the filing list and the combined assessment
    _t30 = (_dt.date.today() - _dt.timedelta(days=30)).isoformat()
    _t400 = (_dt.date.today() - _dt.timedelta(days=400)).isoformat()
    im.execute("INSERT INTO sub_filings VALUES ('o1', 1, '424B5', ?, NULL, NULL, NULL)", (_t30,))
    im.execute("INSERT INTO sub_filings VALUES ('o2', 1, 'S-3', ?, NULL, NULL, NULL)", (_t400,))
    im.execute("INSERT INTO sub_filings VALUES ('o3', 2, '8-K', ?, NULL, '3.02,9.01', NULL)", (_t400,))
    wof = intel.offerings(im, 1)
    assert [l for l, _t in wof["lines"]] == ["🔴", "ℹ️"] and len(wof["filings"]) == 2, wof
    assert intel.offerings(im, 2)["lines"][0][0] == "✅", "an 8-K 3.02 over a year ago is not recent"
    dil1 = intel.dilution(im, 1)
    assert dil1["level"] == "🔴" and dil1["warr"]["count"] == 300000 and dil1["conv"]["lines"] == [], dil1
    assert intel.dilution(im, 2)["level"] == "✅"
    im.close()
    # AI analysis: quote checking, model choice and page rendering (no network)
    from . import ai as ai_mod
    src = ("Item 7. MD&A. Net sales declined 12% due to the loss of our largest customer, Walmart, which "
           "accounted for 38% of net sales in 2024. Our $25.0 million term loan matures on March 31, 2027.")
    res = ai_mod.verify({"answers": [
        {"key": "debt", "found": True, "answer": "A $25M loan matures in 3/2027.",
         "quote": "Our $25.0 million term loan matures on March 31, 2027.", "section": "Item 7"},
        {"key": "customers", "found": True, "answer": "Made up.", "quote": "Amazon accounted for 90% of revenue in every year", "section": "x"},
        {"key": "legal", "found": False, "answer": "Not mentioned in the report.", "quote": "", "section": ""},
        {"key": "unknown", "found": True, "answer": "x", "quote": "y", "section": "z"}],
        "summary": "Summary.", "watch_next": ["Loan", " "]}, src)
    vmap = {a["key"]: a["verified"] for a in res["answers"]}
    assert vmap == {"debt": True, "customers": False, "legal": False}, vmap
    assert res["watch_next"] == ["Loan"], res["watch_next"]
    assert ai_mod.quote_ok("loss of our largest customer, Walmart, which accounted for 38%", ai_mod._norm(src))
    assert ai_mod.pick_model(["models/gemini-2.0-flash", "models/gemini-2.5-flash", "models/gemini-2.5-flash-lite",
                              "models/gemini-3.0-flash-preview", "models/gemini-2.5-pro"]) == "gemini-2.5-flash"
    assert ai_mod.rank_models(["models/gemini-2.0-flash", "models/gemini-2.5-flash-lite", "models/gemini-2.5-flash"]) == ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-flash-lite"]
    # Model switching: quota full -> next model, congestion -> retry and next model. No network.
    from .fetch import FetchError as _FE
    _ok = json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps({"answers": [], "summary": "ok"})}]}}]}).encode()
    _orig_call, _orig_sleep = ai_mod._call, ai_mod.time.sleep
    _script = {}

    def _fake_call(model, body):
        step = _script[model].pop(0)
        if isinstance(step, str):
            raise _FE(step)
        return step
    try:
        ai_mod._call, ai_mod.time.sleep = _fake_call, (lambda s: None)
        _script.update({"A": ["HTTP 429 quota", "HTTP 429 quota"], "B": [_ok]})
        _sp = set()
        _res, _m = ai_mod._generate(["A", "B"], "text", _sp)
        assert _m == "B" and _sp == {"A"} and _res["summary"] == "ok", (_m, _sp)
        _script.update({"A": ["HTTP 429 minute", _ok]})   # per-minute limit: a retry with the same model succeeds
        assert ai_mod._generate(["A"], "text", set())[1] == "A"
        _script.update({"A": ["HTTP 503"] * 3, "B": [_ok]})   # congestion: three attempts, then the next model
        assert ai_mod._generate(["A", "B"], "text", set())[1] == "B"
        _script.update({"A": ["HTTP 429"] * 2, "B": ["HTTP 429"] * 2})
        try:
            ai_mod._generate(["A", "B"], "text", set())
            raise AssertionError("a full quota in every model should raise an error")
        except _FE as _e:
            assert "HTTP 429" in str(_e) and "quota full" in str(_e), _e
    finally:
        ai_mod._call, ai_mod.time.sleep = _orig_call, _orig_sleep
    # Google's quota day starts at midnight in California (winter 08:00 UTC, summer 07:00 UTC)
    _u = lambda *a: _dt.datetime(*a, tzinfo=_dt.timezone.utc)  # noqa: E731
    assert ai_mod.quota_start(_u(2026, 11, 26, 7, 59)) == "2026-11-25T08:00:00+00:00"
    assert ai_mod.quota_start(_u(2026, 11, 26, 8, 15)) == "2026-11-26T08:00:00+00:00"
    assert ai_mod.quota_start(_u(2026, 7, 1, 6, 30)) == "2026-06-30T07:00:00+00:00"
    assert ai_mod.quota_start(_u(2026, 7, 1, 7, 15)) == "2026-07-01T07:00:00+00:00"
    assert [ai_mod._pacific_offset(x) for x in (_u(2026, 11, 26), _u(2026, 7, 1), _u(2026, 3, 8, 9, 59),
                                                 _u(2026, 3, 8, 10, 0), _u(2026, 11, 1, 8, 59), _u(2026, 11, 1, 9, 0))] \
        == [-8, -7, -8, -7, -7, -8]
    tr = ai_mod.trim("Debt note us-gaap:LongTermDebt 2024-01-01 2024-12-31 2025-03-31 2025-06-30 matures 2027. " * 3, 60)
    assert "us-gaap" not in tr and "2024-01-01" not in tr and len(tr) <= 60 and tr.startswith("Debt note"), tr
    fake_ai = {"answers": [dict(res["answers"][0], title="When does debt mature?")],
               "missing": [dict(res["answers"][2], title="Lawsuits")], "hidden": 1,
               "summary": "Summary.", "watch": ["Loan"], "model": "gemini-2.5-flash",
               "created": "2026-11-25T06:00:00+00:00", "docs": ["10-K 20.03.2026"], "error": None}
    _ihtml = templates.env.get_template("_intel.html").render({**base_ctx, "intel": {"ai": fake_ai, "own": None,
        "short": None, "cust": None, "cal": [], "peers": None, "tv": "NYSE:TST", "dil": dil1}})
    assert "When does debt mature?" in _ihtml and "1 answer was hidden" in _ihtml, "ai render"
    assert "Dilution threat: warrants" in _ihtml and "Dilution risk is high" in _ihtml and "Recent share offering" in _ihtml and "300,000" in _ihtml, "warr render"
    pt = views._prob_text("TOP", 2)
    assert "66" in pt and "75" in pt and "7–11 mo" in pt, pt
    bad = factors.PriceSeries("BAD", [(d, 2.0, 350000.0 if i == 5 else 2.1, 1.9, 2.0 if i != 9 else 90000.0, 1e5)
                                      for i, d in enumerate(days[:30])])
    cc, vv = views.clean_candles(bad)
    assert len(cc) == 29 and max(x["high"] for x in cc) < 3 and len(vv) == 29, max(x["high"] for x in cc)
    # Technical picture: a stock falling steadily from $10 to $1 = collapsed and oversold (gem profile)
    from . import ta as ta_mod
    tdays = [(_dt.date(2025, 1, 1) + _dt.timedelta(days=i)).isoformat() for i in range(300)]
    fall = factors.PriceSeries("TAX", [(d, 10 - i * 0.03, (10 - i * 0.03) * 1.01, (10 - i * 0.03) * 0.99,
                                        10 - i * 0.03, 1e5) for i, d in enumerate(tdays)])
    tinfo = ta_mod.signal_ta(fall, tdays[-1], True)
    assert tinfo["rows"] and tinfo["counts"]["🎲"] >= 2, tinfo
    # SEC background: in-memory test database (the real database is not touched)
    import sqlite3 as _sq
    from . import sec_bg
    mem = _sq.connect(":memory:")
    mem.row_factory = _sq.Row
    mem.execute("CREATE TABLE sub_filings (cik INTEGER, accession TEXT, form TEXT, filed TEXT, items TEXT)")
    mem.execute("CREATE TABLE insider_trades (issuer_cik INTEGER, tx_code TEXT, shares REAL, price REAL, "
                "tx_date TEXT, accession TEXT)")
    mem.executemany("INSERT INTO sub_filings VALUES (1, ?, ?, ?, ?)", [
        ("0001-26-000001", "425", "2026-05-15", ""), ("0001-26-000002", "8-K", "2026-07-09", "1.02"),
        ("0001-26-000003", "8-K", "2026-09-08", "5.02,7.01"), ("0001-26-000004", "8-K", "2026-10-29", "5.02"),
        ("0001-26-000005", "8-K", "2026-11-20", "5.02"), ("0001-26-000006", "144", "2026-11-19", ""),
        ("0001-26-000007", "10-Q", "2026-11-05", "")])
    sres = sec_bg.analyze(mem, 1, "2026-11-22", {"net_income_ttm": -4e8, "op_cf_ttm": 7e7})
    titles = [f["title"] for f in sres["findings"]]
    assert sres["findings"][0]["mark"] == "🔴" and "A merger appears to have been cancelled" in titles, titles
    assert any(t.startswith("Frequent management changes") for t in titles) and len(sres["checklist"]) >= 2, sres
    assert sec_bg.filing_lines(sres).startswith("🔴")
    mem.close()
    assert "Level 2/5" in sig_mod.ladder_text(2, "double", 1.0, 4.0) and "complete" in sig_mod.ladder_text(5, "ladder_done", 1.0, 32.0)
    assert "**32×" in lad and lad.count("\n") >= 5, lad
    # Notification card from the latest stored signal (read only, nothing is sent)
    with db() as conn:
        last = conn.execute("SELECT id FROM signals ORDER BY id DESC LIMIT 1").fetchone()
    if last:
        emb = sig_mod.signal_embeds(last[0])[0]
        assert len(emb["description"]) <= 4096 and all(len(f["value"]) <= 1024 for f in emb["fields"]), emb
        print("Notification card OK:", emb["title"])
    views.signal_list("all", "TOP")
    views.signal_list("open", "X")
    # Penny stock benchmark: in-memory test database, 300 stocks and one split error
    from . import bench, quality
    mem = _sq.connect(":memory:")
    mem.execute("CREATE TABLE prices_daily (ticker TEXT, date TEXT, o REAL, h REAL, l REAL, c REAL, v REAL)")
    mem.execute("CREATE TABLE securities (ticker TEXT, is_common INTEGER)")
    for i in range(300):
        t = f"T{i}"
        mem.execute("INSERT INTO securities VALUES (?, 1)", (t,))
        end = 50.0 if i == 0 else 1.0 + (0.10 if i % 2 else -0.10)   # T0 = a 50-fold data error
        mem.execute("INSERT INTO prices_daily VALUES (?, '2026-01-02', 1, 1, 1, 1.0, 1e6)", (t,))
        mem.execute("INSERT INTO prices_daily VALUES (?, '2026-03-02', 1, 1, 1, ?, 1e6)", (t, end))
    br = bench.penny_basket(mem, "2026-01-02", "2026-03-02")
    assert br and br["n"] == 299 and br["dropped"] == 1 and abs(br["median"]) <= 0.10 + 1e-9, br
    mem.close()
    qc = quality.check()
    assert qc["level"] in ("green", "yellow", "red"), qc
    print(f"  data quality: {qc['level']} ({len(qc['issues'])} findings)")
    assert tracks_mod.RULES_VERSION.startswith("K10-")
    print("SELFTEST OK")


def cmd_notify_test(_args) -> None:
    from . import notify
    for channel, state in notify.test_message().items():
        print(f"  {channel:<18} {state}")


def cmd_notify_report(_args) -> None:
    import time as _time
    from . import notify
    init_db()
    notify.collection_report("daily", int(_time.time()) - 86400)


_lock_handle = None


def _acquire_lock(wait: bool = False) -> None:
    """Prevents two collector runs at the same time. wait=True (AI timer): waits for its turn."""
    import fcntl
    global _lock_handle
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _lock_handle = open(config.DATA_DIR / "collect.lock", "w")
    try:
        fcntl.flock(_lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        if not wait:
            sys.exit("Another collector run is in progress. Wait for it to finish (sudo pennystock-cli status).")
        print("Another collector run is in progress: waiting for it to finish...", flush=True)
        fcntl.flock(_lock_handle, fcntl.LOCK_EX)


def cmd_collect(args) -> None:
    from . import jobs
    from . import metrics
    from .collectors import base, companies, form4, prices, sec_filings, textsearch, universe
    init_db()
    _acquire_lock(getattr(args, "wait", False))
    name = args.what
    if name == "daily":
        ok = jobs.daily()
    elif name == "universe":
        ok = base.run("universe", universe.collect)
    elif name == "prices":
        ok = base.run("prices", prices.collect, args.days)
    elif name == "filings":
        ok = base.run("sec-filings", sec_filings.collect, args.days)
    elif name == "form4":
        ok = base.run("form4", form4.collect, args.limit)
    elif name == "companies":
        ok = base.run("companies", companies.collect, args.limit)
    elif name == "text-flags":
        ok = base.run("text-flags", textsearch.collect, args.days)
    elif name == "metrics":
        ok = base.run("metrics", metrics.compute)
    elif name in ("signals", "tracks"):
        from . import signals, tracks
        ok = base.run("signals", tracks.run_daily) and base.run("signals-track", signals.track_daily)
    elif name == "quality":
        from . import quality
        ok = base.run("quality", quality.report)
    elif name == "profiles":
        from .collectors import profiles
        ok = base.run("profiles", profiles.collect, min(args.limit, 300))
    elif name == "ownership":
        from .collectors import ownership
        ok = base.run("ownership", ownership.collect, args.limit)
    elif name == "shorts":
        from .collectors import shorts
        ok = base.run("shorts", shorts.collect)
    elif name == "ai":
        from . import ai
        ok = base.run("ai", ai.collect, min(args.limit, config.AI_DAILY_LIMIT), True)
    elif name == "mood":
        from . import mood
        ok = base.run("mood", mood.compute)
    elif name == "warrants":
        from .collectors import warrants
        ok = base.run("warrants", warrants.collect, min(args.limit, 300))
    elif name == "customers":
        from .collectors import customers
        ok = base.run("customers", customers.collect, min(args.limit, 300))
    else:
        sys.exit(f"Unknown collector: {name}")
    if not ok:
        sys.exit(1)


def cmd_reset_signals(args) -> None:
    from . import signals
    from .collectors import base
    init_db()
    _acquire_lock()
    if not base.run("signals-reset", signals.reset_open, "", "X"):
        sys.exit(1)


def _month_starts(conn, start: str, end: str) -> list:
    days = [r[0] for r in conn.execute("SELECT day FROM price_days WHERE rows > 0 ORDER BY day")]
    out, seen = [], set()
    for d in days:
        if start <= d[:7] <= end and d[:7] not in seen:
            seen.add(d[:7])
            out.append(d)
    return out


def cmd_k10_history(args) -> None:
    """Reconciliation: the Tenbagger Screen on the first trading day of every month.

    The result is written to a file for comparison with an independent backtest. Read only,
    creates no signals and does not change the database.
    """
    import datetime as _dt
    import json as _json
    import time as _time
    from . import metrics, tracks, views
    from .factors import load_prices
    init_db()
    t0 = _time.time()
    ctx = views._NoContext()
    with db() as conn:
        months = _month_starts(conn, args.start, args.end)
        if not months:
            sys.exit("No price days in the chosen range.")
        # Variants for reconciliation (NOT signal rules): fa = fiscal-year FCF instead of 12 months,
        # dv = dollar volume of one day instead of the 20-day average, fadv = both
        res = {d[:7]: {k: set() for k in ("core", "full", "fa", "dv", "fadv")} for d in months}
        cov = set()   # tickers that Pennystock Tool was able to evaluate (financial data and price under $5)
        ciks = [r[0] for r in conn.execute("SELECT DISTINCT cik FROM facts WHERE concept IN ('equity', 'op_cf')")]
        print(f"Months {len(months)} ({months[0]} – {months[-1]}), companies {len(ciks)}. This can take 10–30 min.")
        evaluated = 0
        for n, cik in enumerate(ciks, 1):
            data = metrics.load_company(conn, cik)
            ticker = tracks.ticker_for(data)
            if not ticker:
                continue
            ps = load_prices(conn, ticker)
            if not len(ps):
                continue
            for d in months:
                i = ps.index_on_or_before(d)
                if i is None or not (0 < ps.c[i] < config.SCOPE_MAX_PRICE):
                    continue
                ev = tracks.evaluate_k10(conn, cik, _dt.date.fromisoformat(d), data, ps, "neutral", ctx)
                evaluated += 1
                cov.add(ticker)
                ch = ev.get("checks") or {}
                if ch.get("core"):
                    res[d[:7]]["core"].add(ticker)
                if ev.get("signal"):
                    res[d[:7]]["full"].add(ticker)
                base_ok = all(ch.get(k) for k in ("price", "pb", "mcap", "revg", "low", "dil"))
                if base_ok:
                    fa = metrics.annual_fcf(data, d)
                    fa_ok = fa is not None and fa > 0
                    dv_ok = i >= 1 and (ps.c[i - 1] or 0) * (ps.v[i - 1] or 0) >= tracks.K10_MIN_DOLLAR_VOL
                    if ch.get("adv") and fa_ok:
                        res[d[:7]]["fa"].add(ticker)
                    if dv_ok and ch.get("fcf"):
                        res[d[:7]]["dv"].add(ticker)
                    if dv_ok and fa_ok:
                        res[d[:7]]["fadv"].add(ticker)
            if n % 250 == 0:
                print(f"  ... {n}/{len(ciks)} companies, {evaluated} evaluations, {_time.time() - t0:.0f} s")
    out = config.DATA_DIR / "k10_history.txt"
    lines = ["# Pennystock Tool: Tenbagger Screen on the first trading day of each month (reconciliation).",
             "# core = same conditions as in the QuantConnect study, full = Pennystock Tool signal (plus data check and danger flags)",
             "PENNYSTOCK = {"]
    for d in months:
        r = res[d[:7]]
        lines.append(f'    "{d[:7]}": {_json.dumps({k: sorted(v) for k, v in r.items()})},')
        print(f"  {d}: core conditions {len(r['core'])} · signal {len(r['full'])}")
    lines.append("}")
    lines.append("# Tickers that Pennystock Tool was able to evaluate: separates coverage gaps from calculation differences")
    lines.append(f"PENNYSTOCK_COV = {_json.dumps(sorted(cov))}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Done in {_time.time() - t0:.0f} s. File: {out}")


def cmd_k10_why(args) -> None:
    """Shows why a company passed or failed the Tenbagger Screen on a given day."""
    import datetime as _dt
    from . import fmt, metrics, tracks, views
    from .factors import load_prices
    init_db()
    with db() as conn:
        row = conn.execute("SELECT cik FROM securities WHERE ticker = ? AND cik IS NOT NULL "
                           "ORDER BY active DESC LIMIT 1", (args.ticker.upper(),)).fetchone()
        if not row:
            sys.exit(f"Ticker {args.ticker} not found.")
        when = args.date
        if len(when) == 7:
            ms = _month_starts(conn, when, when)
            if not ms:
                sys.exit(f"No price days for month {when}.")
            when = ms[0]
        data = metrics.load_company(conn, row[0])
        ps = load_prices(conn, tracks.ticker_for(data) or args.ticker.upper())
        ev = tracks.evaluate_k10(conn, row[0], _dt.date.fromisoformat(when), data, ps, "neutral", views._NoContext())
    m = ev.get("metrics") or {}
    t = ev.get("tech") or {}
    print(f"{args.ticker.upper()} · CIK {row[0]} · {when}")
    print(f"  price {ev.get('price')} · P/B {m.get('pb')} · FCF 12 mo {fmt.usd(m.get('fcf_ttm'))} · "
          f"market cap {fmt.usd(m.get('market_cap'))} · daily dollar volume {fmt.usd(t.get('adv20'))}")
    print(f"  revenue growth {m.get('revenue_growth')} · dilution {m.get('dilution_pct')}% · "
          f"shares {m.get('shares')} ({m.get('shares_date')})")
    for r in ev["reasons"]:
        print("  " + r["text"])
    for r in ev["rejections"]:
        print("  " + r)
    print(f"  Core conditions (study comparison): {'yes' if (ev.get('checks') or {}).get('core') else 'no'} · "
          f"signal: {'yes' if ev.get('signal') else 'no'}")


def cmd_backfill(args) -> None:
    from . import jobs
    init_db()
    _acquire_lock()
    if not jobs.backfill(args.days):
        sys.exit(1)


def cmd_status(_args) -> None:
    from . import jobs
    init_db()
    s = jobs.status()
    print("Collectors (latest run):")
    for r in s["runs"]:
        state = "OK   " if r["ok"] else ("RUN  " if r["finished"] is None else "ERROR")
        print(f"  {state} {r['name']:<22} rows={r['rows']:<8} {r['message'] or ''}")
    print("Data:")
    for key, value in s["counts"].items():
        print(f"  {key:<36} {value}")
    print(f"Database {s['db_mb']} MB · free disk {s['disk_free_gb']} GB ({s['disk_used_pct']}% used)")


def main() -> None:
    parser = argparse.ArgumentParser(prog="pennystock-cli", description="Pennystock Tool maintenance")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Create the database").set_defaults(func=cmd_init)
    p = sub.add_parser("create-user", help="Create a user (password + 2FA)")
    p.add_argument("username")
    p.set_defaults(func=cmd_create_user)
    p = sub.add_parser("reset-password", help="Change a user's password")
    p.add_argument("username")
    p.set_defaults(func=cmd_reset_password)
    p = sub.add_parser("reset-totp", help="Change a user's 2FA")
    p.add_argument("username")
    p.set_defaults(func=cmd_reset_totp)
    p = sub.add_parser("unlock", help="Remove a sign-in lock")
    p.add_argument("username")
    p.set_defaults(func=cmd_unlock)
    sub.add_parser("logout-all", help="Sign out all sessions").set_defaults(func=cmd_logout_all)
    p = sub.add_parser("log", help="Show the event log")
    p.add_argument("-n", "--count", type=int, default=30)
    p.set_defaults(func=cmd_log)
    sub.add_parser("selftest", help="Check that every part works").set_defaults(func=cmd_selftest)
    p = sub.add_parser("collect", help="Run a collector: daily, universe, prices, filings, form4")
    p.add_argument("what", choices=["daily", "universe", "prices", "filings", "form4", "companies", "text-flags", "metrics", "signals", "tracks", "profiles", "quality", "ownership", "shorts", "customers", "warrants", "mood", "ai"])
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--limit", type=int, default=5000)
    p.add_argument("--wait", action="store_true", help="Wait if another collector run is in progress (AI timer)")
    p.set_defaults(func=cmd_collect)
    p = sub.add_parser("backfill", help="Fetch history (default 2 years)")
    p.add_argument("--days", type=int, default=725)
    p.set_defaults(func=cmd_backfill)
    sub.add_parser("status", help="Status of collectors and data").set_defaults(func=cmd_status)
    p = sub.add_parser("reset-signals", help="Archive and delete signals and recalculate them with the current rules")
    p.add_argument("--track", choices=["all", "X"], default="all")
    p.set_defaults(func=cmd_reset_signals)
    p = sub.add_parser("k10-history", help="Reconciliation: Tenbagger Screen month by month for comparison with a backtest")
    p.add_argument("--start", default="2025-04", help="first month YYYY-MM")
    p.add_argument("--end", default="2026-10", help="last month YYYY-MM")
    p.set_defaults(func=cmd_k10_history)
    p = sub.add_parser("k10-why", help="Why a company passed or failed the Tenbagger Screen (e.g. k10-why SSTK 2026-03)")
    p.add_argument("ticker")
    p.add_argument("date", help="YYYY-MM (first trading day of the month) or YYYY-MM-DD")
    p.set_defaults(func=cmd_k10_why)
    sub.add_parser("notify-test", help="Send a test message to Discord and/or Telegram").set_defaults(func=cmd_notify_test)
    sub.add_parser("notify-report", help="Send the collection report now (last 24 h)").set_defaults(func=cmd_notify_report)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
