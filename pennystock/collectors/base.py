# free signals: https://194-242-56-10.sslip.io/m/gh
"""Bookkeeping of collector runs: every run is stored in the table collector_runs."""

import time

from ..db import db


def run(name: str, fn, *args, **kwargs) -> bool:
    started = int(time.time())
    with db() as conn:
        run_id = conn.execute(
            "INSERT INTO collector_runs (name, started, ok, rows, message) VALUES (?, ?, 0, 0, ?)",
            (name, started, "running"),
        ).lastrowid
    print(f"[{name}] started", flush=True)
    try:
        rows, message = fn(*args, **kwargs)
        ok = 1
    except Exception as e:  # noqa: BLE001 - the error is recorded and the next collector continues
        rows, message, ok = 0, f"{type(e).__name__}: {e}"[:500], 0
    with db() as conn:
        conn.execute(
            "UPDATE collector_runs SET finished = ?, ok = ?, rows = ?, message = ? WHERE id = ?",
            (int(time.time()), ok, rows, message, run_id),
        )
        conn.execute("DELETE FROM collector_runs WHERE started < ?", (started - 180 * 24 * 3600,))
    status = "OK" if ok else "ERROR"
    print(f"[{name}] {status} rows={rows} {message} ({int(time.time()) - started} s)", flush=True)
    return bool(ok)
