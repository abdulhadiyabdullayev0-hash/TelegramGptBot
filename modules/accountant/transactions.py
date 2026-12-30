# -*- coding: utf-8 -*-
"""Shaxsiy Hisobchi — tranzaksiyalar (kirim/chiqim, tahrirlash, o'chirish).

Pul butun son (so'm) sifatida saqlanadi: float bilan moliyaviy yaxlitlash
xatosi bo'lmasin. Har bir yozuv client_id + user_id bilan bog'langan.
"""

import json
import re
import sqlite3

from .database import now_iso, month_bounds, write_tx

KINDS = ("income", "expense")
MAX_AMOUNT = 1_000_000_000_000
MAX_NOTE = 200
MAX_CATEGORY = 40

DEFAULT_CATEGORIES = {
    "income": [("ish haqi", "💼"), ("loyiha", "🧑‍💻"), ("sovg'a", "🎁"), ("boshqa", "➕")],
    "expense": [
        ("oziq-ovqat", "🍞"),
        ("transport", "🚌"),
        ("kommunal", "💡"),
        ("ijara", "🏠"),
        ("sog'liq", "💊"),
        ("o'qish", "📚"),
        ("kiyim", "👕"),
        ("boshqa", "➖"),
    ],
}

DEFAULT_ACCOUNT = "Asosiy"

_AMOUNT_RE = re.compile(r"^\d{1,15}$")


def parse_amount(value):
    """Summani butun songa aylantiradi; float, bool va matn-axlat rad etiladi."""
    if isinstance(value, bool) or value is None:
        raise ValueError("Summa butun son bo'lishi kerak")
    if isinstance(value, int):
        amount = value
    elif isinstance(value, str):
        raw = value.strip().replace(" ", "").replace("_", "")
        if not _AMOUNT_RE.match(raw):
            raise ValueError("Summa faqat raqamlardan iborat bo'lishi kerak")
        amount = int(raw)
    else:
        raise ValueError("Summa butun son bo'lishi kerak")
    if amount <= 0:
        raise ValueError("Summa noldan katta bo'lishi kerak")
    if amount > MAX_AMOUNT:
        raise ValueError("Summa juda katta")
    return amount


def clean_note(value):
    text = " ".join(str(value or "").split())
    if len(text) > MAX_NOTE:
        raise ValueError(f"Izoh {MAX_NOTE} belgidan oshmasligi kerak")
    return text


def clean_category(value):
    text = " ".join(str(value or "").split()).lower()
    text = text[:MAX_CATEGORY]
    return text or "boshqa"


def _check_kind(kind):
    if kind not in KINDS:
        raise ValueError("Turi income yoki expense bo'lishi kerak")
    return kind


def ensure_user(conn, client_id, user_id):
    """Foydalanuvchi, uning asosiy hisobi va standart kategoriyalarini yaratadi."""
    with write_tx(conn):
        conn.execute(
            "INSERT OR IGNORE INTO acc_users (client_id, user_id, created_at) VALUES (?,?,?)",
            (client_id, user_id, now_iso()),
        )
        conn.execute(
            "INSERT OR IGNORE INTO acc_accounts "
            "(client_id, user_id, name, kind, opening_balance, created_at) "
            "VALUES (?,?,?,'cash',0,?)",
            (client_id, user_id, DEFAULT_ACCOUNT, now_iso()),
        )
        for kind, items in DEFAULT_CATEGORIES.items():
            for name, emoji in items:
                conn.execute(
                    "INSERT OR IGNORE INTO acc_categories "
                    "(client_id, user_id, name, kind, emoji, is_system) VALUES (?,?,?,?,?,1)",
                    (client_id, user_id, name, kind, emoji),
                )


def default_account_id(conn, client_id, user_id):
    row = conn.execute(
        "SELECT id FROM acc_accounts WHERE client_id=? AND user_id=? ORDER BY id LIMIT 1",
        (client_id, user_id),
    ).fetchone()
    return row["id"] if row else None


def resolve_category_id(conn, client_id, user_id, kind, name):
    """Kategoriyani topadi; yo'q bo'lsa foydalanuvchi uchun yaratadi."""
    kind = _check_kind(kind)
    name = clean_category(name)
    row = conn.execute(
        "SELECT id FROM acc_categories WHERE client_id=? AND user_id=? AND kind=? AND name=?",
        (client_id, user_id, kind, name),
    ).fetchone()
    if row:
        return row["id"]
    cur = conn.execute(
        "INSERT INTO acc_categories (client_id, user_id, name, kind, emoji, is_system) "
        "VALUES (?,?,?,?,'',0)",
        (client_id, user_id, name, kind),
    )
    return cur.lastrowid


def _row_to_dict(row):
    return dict(row) if row is not None else None


def _audit(conn, client_id, user_id, tx_id, action, before, after):
    conn.execute(
        "INSERT INTO acc_audit (client_id, user_id, tx_id, action, before_json, after_json, ts) "
        "VALUES (?,?,?,?,?,?,?)",
        (
            client_id,
            user_id,
            tx_id,
            action,
            json.dumps(before, ensure_ascii=False, sort_keys=True) if before else None,
            json.dumps(after, ensure_ascii=False, sort_keys=True) if after else None,
            now_iso(),
        ),
    )


def add_transaction(
    conn,
    client_id,
    user_id,
    kind,
    amount,
    category=None,
    note="",
    request_key=None,
    occurred_at=None,
):
    """Kirim/chiqim qo'shadi.

    request_key (masalan widget_query.id) takroriy yozuvdan himoya qiladi:
    bir xil kalit bilan ikkinchi chaqiruv yangi yozuv yaratmaydi.
    """
    kind = _check_kind(kind)
    amount = parse_amount(amount)
    note = clean_note(note)
    occurred_at = occurred_at or now_iso()
    if request_key is not None:
        request_key = str(request_key).strip()[:128] or None

    ensure_user(conn, client_id, user_id)

    try:
        with write_tx(conn):
            account_id = default_account_id(conn, client_id, user_id)
            if not account_id:
                raise ValueError("Hisob topilmadi")
            category_id = resolve_category_id(conn, client_id, user_id, kind, category)
            cur = conn.execute(
                "INSERT INTO acc_transactions "
                "(client_id, user_id, account_id, category_id, kind, amount, note, "
                " occurred_at, created_at, request_key) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    client_id,
                    user_id,
                    account_id,
                    category_id,
                    kind,
                    amount,
                    note,
                    occurred_at,
                    now_iso(),
                    request_key,
                ),
            )
            tx_id = cur.lastrowid
            row = _row_to_dict(
                conn.execute("SELECT * FROM acc_transactions WHERE id=?", (tx_id,)).fetchone()
            )
            _audit(conn, client_id, user_id, tx_id, "create", None, row)
    except sqlite3.IntegrityError:
        existing = conn.execute(
            "SELECT id FROM acc_transactions WHERE client_id=? AND user_id=? AND request_key=?",
            (client_id, user_id, request_key),
        ).fetchone()
        if existing:
            return {"id": existing["id"], "created": False}
        raise
    return {"id": tx_id, "created": True}


def get_transaction(conn, client_id, user_id, tx_id):
    return _row_to_dict(
        conn.execute(
            "SELECT * FROM acc_transactions "
            "WHERE id=? AND client_id=? AND user_id=? AND deleted_at IS NULL",
            (tx_id, client_id, user_id),
        ).fetchone()
    )


def edit_transaction(conn, client_id, user_id, tx_id, **fields):
    current = get_transaction(conn, client_id, user_id, tx_id)
    if not current:
        raise ValueError("Yozuv topilmadi")

    updates = {}
    if "amount" in fields:
        updates["amount"] = parse_amount(fields["amount"])
    if "note" in fields:
        updates["note"] = clean_note(fields["note"])
    if "kind" in fields:
        updates["kind"] = _check_kind(fields["kind"])
    if "occurred_at" in fields and fields["occurred_at"]:
        updates["occurred_at"] = str(fields["occurred_at"])[:19]
    if not updates:
        return current

    with write_tx(conn):
        if "kind" in updates or "category" in fields:
            kind = updates.get("kind", current["kind"])
            category_id = resolve_category_id(
                conn, client_id, user_id, kind, fields.get("category") or "boshqa"
            )
            updates["category_id"] = category_id
        updates["updated_at"] = now_iso()
        assignments = ", ".join(f"{key}=?" for key in updates)
        conn.execute(
            f"UPDATE acc_transactions SET {assignments} "
            "WHERE id=? AND client_id=? AND user_id=? AND deleted_at IS NULL",
            (*updates.values(), tx_id, client_id, user_id),
        )
        after = _row_to_dict(
            conn.execute("SELECT * FROM acc_transactions WHERE id=?", (tx_id,)).fetchone()
        )
        _audit(conn, client_id, user_id, tx_id, "update", current, after)
    return after


def delete_transaction(conn, client_id, user_id, tx_id):
    current = get_transaction(conn, client_id, user_id, tx_id)
    if not current:
        raise ValueError("Yozuv topilmadi")
    with write_tx(conn):
        conn.execute(
            "UPDATE acc_transactions SET deleted_at=?, updated_at=? "
            "WHERE id=? AND client_id=? AND user_id=?",
            (now_iso(), now_iso(), tx_id, client_id, user_id),
        )
        _audit(conn, client_id, user_id, tx_id, "delete", current, None)
    return True


def list_transactions(conn, client_id, user_id, limit=10, offset=0, month=None):
    sql = (
        "SELECT t.*, c.name AS category, c.emoji AS emoji FROM acc_transactions t "
        "LEFT JOIN acc_categories c ON c.id = t.category_id "
        "WHERE t.client_id=? AND t.user_id=? AND t.deleted_at IS NULL"
    )
    params = [client_id, user_id]
    if month:
        start, end = month_bounds(month)
        sql += " AND t.occurred_at >= ? AND t.occurred_at < ?"
        params.extend([start, end])
    sql += " ORDER BY t.occurred_at DESC, t.id DESC LIMIT ? OFFSET ?"
    params.extend([int(limit), int(offset)])
    return [_row_to_dict(row) for row in conn.execute(sql, params).fetchall()]


def audit_log(conn, client_id, user_id, tx_id):
    rows = conn.execute(
        "SELECT action, before_json, after_json, ts FROM acc_audit "
        "WHERE client_id=? AND user_id=? AND tx_id=? ORDER BY id",
        (client_id, user_id, tx_id),
    ).fetchall()
    return [dict(row) for row in rows]
