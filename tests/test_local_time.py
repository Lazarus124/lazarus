"""Logs y pantallas en la zona horaria del equipo; la base sigue en UTC."""
import json
import os
import time

import pytest

from lazarus import db as dbmod, usage
from lazarus.db import DB
from lazarus.runlog import RunLogger


@pytest.fixture
def buenos_aires(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("tzset solo existe en POSIX")
    monkeypatch.setenv("TZ", "America/Argentina/Buenos_Aires")
    time.tzset()
    yield
    monkeypatch.delenv("TZ")
    time.tzset()


def test_fmt_local_converts_utc(buenos_aires):
    assert dbmod.fmt_local("2026-12-03T03:28:00+00:00") == "2026-12-03 00:28"
    assert dbmod.fmt_local("2026-12-03T02:00:00Z", "%Y-%m-%d") == "2026-12-02"
    assert dbmod.fmt_local(None) == ""


def test_log_lines_use_local_offset(buenos_aires, tmp_path):
    log = RunLogger(DB(tmp_path / "t.db"), tmp_path / "logs")
    log.emit({"event": "x"})
    f = log.log_file()
    assert f.name == f"lazarus-{dbmod.today_local()}.jsonl"
    ts = json.loads(f.read_text().splitlines()[-1])["ts"]
    assert ts.endswith("-03:00")


def test_month_usage_follows_local_month(buenos_aires, tmp_path, monkeypatch):
    db = DB(tmp_path / "t.db")
    local = dbmod.local_now()
    first = local.replace(day=1, hour=0, minute=30, second=0, microsecond=0)
    db.execute("INSERT INTO usage_log (service, operation, units, run_id, created_at) VALUES (?,?,?,?,?)",
               ("brightdata", "x", 5, None, dbmod.utc_from_local(first)))
    # 23:30 del último día del mes anterior (hora local) ya es el día 1 en UTC: no cuenta para este mes.
    from datetime import timedelta
    db.execute("INSERT INTO usage_log (service, operation, units, run_id, created_at) VALUES (?,?,?,?,?)",
               ("brightdata", "x", 7, None, dbmod.utc_from_local(first - timedelta(hours=1))))
    assert usage.month_total(db, "brightdata") == 5
