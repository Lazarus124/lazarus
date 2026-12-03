"""Conexión a SQLite. Una conexión compartida, protegida con un lock."""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")


def now() -> str:
    """Momento actual para guardar en la base: siempre en UTC, así las comparaciones de texto funcionan.
    Para mostrar o registrar en logs se usa la hora local del equipo (local_now, fmt_local)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def local_now() -> datetime:
    """Hora actual en la zona horaria configurada en el equipo."""
    return datetime.now().astimezone()


def today_local() -> str:
    return local_now().date().isoformat()


def to_local(ts: str | None) -> datetime | None:
    """Convierte una fecha guardada (UTC, con Z u offset) a la hora local del equipo."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone()


def fmt_local(ts: str | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    """Fecha guardada → texto en hora local. Si no se puede leer, devuelve el texto tal cual."""
    dt = to_local(ts)
    return dt.strftime(fmt) if dt else (str(ts or "")[:len(fmt) + 2])


def utc_from_local(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: Path | str):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self._con = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA foreign_keys = ON")
        self._con.execute("PRAGMA journal_mode = WAL")
        self._con.executescript(SCHEMA.read_text(encoding="utf-8"))
        self._migrate()

    def _migrate(self) -> None:
        """Agrega columnas nuevas a bases creadas con versiones anteriores."""
        cols = {r[1] for r in self._con.execute("PRAGMA table_info(search)")}
        if "remote" not in cols:
            self._con.execute("ALTER TABLE search ADD COLUMN remote INTEGER NOT NULL DEFAULT 0")
        if "level" not in cols:
            self._con.execute("ALTER TABLE search ADD COLUMN level TEXT")
        if "freshness" not in cols:
            self._con.execute("ALTER TABLE search ADD COLUMN freshness TEXT")
        if "modalities" not in cols:
            self._con.execute("ALTER TABLE search ADD COLUMN modalities TEXT")
            self._con.execute("ALTER TABLE search ADD COLUMN part_time INTEGER NOT NULL DEFAULT 0")
            self._con.execute("UPDATE search SET modalities = '[\"remote\"]' WHERE remote = 1")
        if "employment_type" not in {r[1] for r in self._con.execute("PRAGMA table_info(job_analysis)")}:
            self._con.execute("ALTER TABLE job_analysis ADD COLUMN employment_type TEXT")
        job_cols = {r[1] for r in self._con.execute("PRAGMA table_info(job)")}
        if "closed" not in job_cols:
            self._con.execute("ALTER TABLE job ADD COLUMN closed INTEGER NOT NULL DEFAULT 0")
            self._con.execute("ALTER TABLE job ADD COLUMN closed_checked_at TEXT")
        if "file_blob" not in {r[1] for r in self._con.execute("PRAGMA table_info(cv)")}:
            self._con.execute("ALTER TABLE cv ADD COLUMN file_blob BLOB")
        if "posted_on" not in {r[1] for r in self._con.execute("PRAGMA table_info(job_analysis)")}:
            self._con.execute("ALTER TABLE job_analysis ADD COLUMN posted_on TEXT")
        analysis_cols = {r[1] for r in self._con.execute("PRAGMA table_info(job_analysis)")}
        if "job_area" not in analysis_cols:
            self._con.execute("ALTER TABLE job_analysis ADD COLUMN job_area TEXT")
            self._con.execute("ALTER TABLE job_analysis ADD COLUMN languages_json TEXT")
        if "options_json" not in cols:
            self._con.execute("ALTER TABLE search ADD COLUMN options_json TEXT NOT NULL DEFAULT '{}'")
        domain_cols = {r[1] for r in self._con.execute("PRAGMA table_info(domain)")}
        if "kind" not in domain_cols:
            self._con.execute("ALTER TABLE domain ADD COLUMN kind TEXT NOT NULL DEFAULT 'general'")
        if "sector" not in domain_cols:
            self._con.execute("ALTER TABLE domain ADD COLUMN sector TEXT NOT NULL DEFAULT 'general'")
        self._con.commit()

    def execute(self, sql: str, params: tuple | list = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._con.execute(sql, params)
            self._con.commit()
            return cur

    def query(self, sql: str, params: tuple | list = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._con.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | list = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def close(self) -> None:
        with self._lock:
            self._con.close()
