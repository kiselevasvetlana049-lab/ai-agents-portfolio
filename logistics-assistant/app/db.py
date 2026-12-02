"""Слой данных: две отдельные базы SQLite.

main_db  (data/app.db)    — клиенты, заказы, скрипты КЦ, журнал синхронизаций.
dialogs_db (data/dialogs.db) — обращения и сообщения ассистента (п. 12 ТЗ:
                           диалоги хранятся в отдельной базе, в отдельных таблицах).
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from app.config import settings
from app.logging_setup import log


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def main_db():
    settings.ensure_dirs()
    conn = sqlite3.connect(settings.main_db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def dialogs_db():
    settings.ensure_dirs()
    conn = sqlite3.connect(settings.dialogs_db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


_MAIN_SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tms_id          TEXT UNIQUE NOT NULL,
    name            TEXT NOT NULL,
    company         TEXT,
    phone           TEXT,
    email           TEXT,
    contract_number TEXT,
    notify_email    INTEGER NOT NULL DEFAULT 1,
    notify_sms      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    tms_id           TEXT UNIQUE NOT NULL,
    number           TEXT NOT NULL,
    client_id        INTEGER NOT NULL REFERENCES clients(id),
    status           TEXT NOT NULL,
    status_comment   TEXT,
    from_city        TEXT,
    to_city          TEXT,
    cargo            TEXT,
    weight_kg        REAL,
    price            REAL,
    planned_date     TEXT,
    status_changed_at TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_status_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id   INTEGER NOT NULL REFERENCES orders(id),
    old_status TEXT,
    new_status TEXT NOT NULL,
    changed_at TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT '1С:ТМС'
);

CREATE TABLE IF NOT EXISTS scripts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tms_id     TEXT UNIQUE NOT NULL,
    code       TEXT NOT NULL,
    title      TEXT NOT NULL,
    topic      TEXT NOT NULL,
    body       TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at     TEXT NOT NULL,
    finished_at    TEXT,
    mode           TEXT NOT NULL,              -- initial | update
    status         TEXT NOT NULL DEFAULT 'ok', -- ok | error
    clients_cnt    INTEGER NOT NULL DEFAULT 0,
    orders_cnt     INTEGER NOT NULL DEFAULT 0,
    scripts_cnt    INTEGER NOT NULL DEFAULT 0,
    status_updates INTEGER NOT NULL DEFAULT 0,
    error          TEXT
);

CREATE TABLE IF NOT EXISTS sync_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_client ON orders(client_id);
CREATE INDEX IF NOT EXISTS idx_history_order ON order_status_history(order_id);
"""

_DIALOGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS dialogs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id     INTEGER NOT NULL,
    client_name   TEXT NOT NULL,
    order_id      INTEGER,
    order_number  TEXT,
    status        TEXT NOT NULL DEFAULT 'active', -- active | escalated | in_progress | closed
    operator_name TEXT,
    created_at    TEXT NOT NULL,
    escalated_at  TEXT,
    closed_at     TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_id  INTEGER NOT NULL REFERENCES dialogs(id),
    role       TEXT NOT NULL, -- user | assistant | system | operator
    content    TEXT NOT NULL,
    meta       TEXT,          -- JSON: уверенность, найденные скрипты, источник ответа
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_dialog ON messages(dialog_id);
CREATE INDEX IF NOT EXISTS idx_dialogs_client ON dialogs(client_id);
"""


def init_databases() -> None:
    settings.ensure_dirs()
    with main_db() as conn:
        conn.executescript(_MAIN_SCHEMA)
    with dialogs_db() as conn:
        conn.executescript(_DIALOGS_SCHEMA)
    log.info("Базы данных инициализированы: %s, %s", settings.main_db_path, settings.dialogs_db_path)


def get_sync_state(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM sync_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_sync_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO sync_state (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
