"""Слой данных: одна SQLite-база (data/agent.db)."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

from agent.config import settings


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


@contextmanager
def db():
    settings.ensure_dirs()
    conn = sqlite3.connect(settings.db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clients (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT NOT NULL,
    company TEXT,
    phone   TEXT,
    email   TEXT,
    channel TEXT NOT NULL DEFAULT 'lk'  -- lk | sms | email — куда уходит предупреждение
);

CREATE TABLE IF NOT EXISTS trips (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    number        TEXT NOT NULL,
    client_id     INTEGER NOT NULL REFERENCES clients(id),
    from_city     TEXT NOT NULL,
    to_city       TEXT NOT NULL,
    distance_km   REAL NOT NULL,
    remaining_km  REAL NOT NULL,
    speed_kmh     REAL NOT NULL,
    delay_min     REAL NOT NULL DEFAULT 0,   -- накопленная задержка: пробки, ремонт и т.п.
    reason        TEXT,                      -- причина последней задержки (для предупреждения)
    window_start  TEXT NOT NULL,             -- обещанное окно из 1С:ТМС
    window_end    TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'active', -- active|at_risk|resolved|accepted_late|rescheduled|delivered
    warned_at     TEXT,                      -- одно предупреждение на рейс
    chosen_option INTEGER,
    resolved_at   TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id    INTEGER,
    type       TEXT NOT NULL,   -- TRAFFIC_ALERT | ETA_SHIFTED | CLIENT_RESPONSE | DELIVERED | RESCHEDULED
    payload    TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS warnings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id       INTEGER NOT NULL REFERENCES trips(id),
    text          TEXT NOT NULL,
    reason        TEXT,
    delay_from_min INTEGER NOT NULL,
    delay_to_min   INTEGER NOT NULL,
    options_json  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'sent',  -- sent | answered
    created_at    TEXT NOT NULL,
    answered_at   TEXT
);

CREATE TABLE IF NOT EXISTS crm_cards (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id     INTEGER NOT NULL,
    warning_id  INTEGER,
    note        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id    INTEGER NOT NULL,
    client_id  INTEGER NOT NULL,
    channel    TEXT NOT NULL,
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trips_client ON trips(client_id);
CREATE INDEX IF NOT EXISTS idx_events_trip ON events(trip_id);
"""


def init_db() -> None:
    settings.ensure_dirs()
    with db() as conn:
        conn.executescript(_SCHEMA)


def get_state(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO state (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def add_event(conn: sqlite3.Connection, trip_id: int, type_: str, payload: str = "") -> None:
    conn.execute(
        "INSERT INTO events (trip_id, type, payload, created_at) VALUES (?, ?, ?, ?)",
        (trip_id, type_, payload, datetime.now().isoformat(timespec="seconds")),
    )


def demo_now(conn: sqlite3.Connection) -> datetime:
    """Текущее «дорожное» демо-время (ускоренное)."""
    raw = get_state(conn, "demo_now")
    return parse(raw) if raw else datetime.now().replace(microsecond=0)


def demo_now_str(conn: sqlite3.Connection) -> str:
    return iso(demo_now(conn))


def shift_demo(conn: sqlite3.Connection, minutes: float) -> datetime:
    now = demo_now(conn) + timedelta(minutes=minutes)
    set_state(conn, "demo_now", now.isoformat(timespec="minutes"))
    return now
