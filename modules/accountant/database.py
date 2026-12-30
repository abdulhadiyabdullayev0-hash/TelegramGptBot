# -*- coding: utf-8 -*-
"""Shaxsiy Hisobchi — ma'lumotlar bazasi qatlami.

Har bir yozuv (client_id, user_id) juftligi bilan izolyatsiya qilinadi:
client_id — ALTRON platformasidagi bot, user_id — o'sha botga yozgan Telegram
foydalanuvchisi. Bu juftliksiz hech qanday so'rov bajarilmaydi.
"""

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

SCHEMA_VERSION = 1

TASHKENT = ZoneInfo("Asia/Tashkent")

SCHEMA = """
CREATE TABLE IF NOT EXISTS acc_users (
    client_id  INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    currency   TEXT NOT NULL DEFAULT 'UZS',
    tz         TEXT NOT NULL DEFAULT 'Asia/Tashkent',
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, user_id)
);

CREATE TABLE IF NOT EXISTS acc_accounts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id       INTEGER NOT NULL,
    user_id         INTEGER NOT NULL,
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'cash',
    opening_balance INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    UNIQUE (client_id, user_id, name)
);

CREATE TABLE IF NOT EXISTS acc_categories (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    name      TEXT NOT NULL,
    kind      TEXT NOT NULL CHECK (kind IN ('income', 'expense')),
    emoji     TEXT NOT NULL DEFAULT '',
    is_system INTEGER NOT NULL DEFAULT 0,
    UNIQUE (client_id, user_id, kind, name)
);

CREATE TABLE IF NOT EXISTS acc_transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id   INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    account_id  INTEGER NOT NULL REFERENCES acc_accounts(id),
    category_id INTEGER REFERENCES acc_categories(id),
    kind        TEXT NOT NULL CHECK (kind IN ('income', 'expense')),
    amount      INTEGER NOT NULL CHECK (amount > 0),
    note        TEXT NOT NULL DEFAULT '',
    occurred_at TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT,
    deleted_at  TEXT,
    request_key TEXT,
    UNIQUE (client_id, user_id, request_key)
);

CREATE INDEX IF NOT EXISTS idx_acc_tx_list
    ON acc_transactions (client_id, user_id, occurred_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_acc_tx_month
    ON acc_transactions (client_id, user_id, deleted_at, occurred_at);

CREATE TABLE IF NOT EXISTS acc_budgets (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id    INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    category_id  INTEGER NOT NULL REFERENCES acc_categories(id),
    period       TEXT NOT NULL,
    limit_amount INTEGER NOT NULL CHECK (limit_amount > 0),
    UNIQUE (client_id, user_id, category_id, period)
);

CREATE TABLE IF NOT EXISTS acc_audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id   INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    tx_id       INTEGER NOT NULL,
    action      TEXT NOT NULL CHECK (action IN ('create', 'update', 'delete')),
    before_json TEXT,
    after_json  TEXT,
    ts          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_acc_audit_tx
    ON acc_audit (client_id, user_id, tx_id, id DESC);
"""


def connect(db_path):
    """WAL + busy_timeout: asosiy bot bilan bitta faylda ham bloklanmaydi."""
    conn = sqlite3.connect(str(db_path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_schema(conn):
    conn.executescript(SCHEMA)
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    return SCHEMA_VERSION


@contextmanager
def write_tx(conn):
    """BEGIN IMMEDIATE: yozuv paytida yarim holat qolmaydi."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def now_iso():
    return datetime.now(TASHKENT).isoformat(timespec="seconds")


def month_bounds(month):
    """'2026-12' -> ('2026-12-01', '2027-01-01') yoki ValueError."""
    try:
        start = datetime.strptime(month, "%Y-%m").date()
    except (TypeError, ValueError):
        raise ValueError("Oy formati YYYY-MM bo'lishi kerak")
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return start.isoformat(), end.isoformat()


def current_month():
    return datetime.now(TASHKENT).strftime("%Y-%m")
