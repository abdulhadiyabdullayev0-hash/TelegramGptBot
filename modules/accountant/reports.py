# -*- coding: utf-8 -*-
"""Shaxsiy Hisobchi — hisobotlar va widget uchun kompakt holat.

Telegram HTML widget state'i 1024 baytdan oshmasligi kerak, shuning uchun
holat qisqa kalitlar bilan yig'iladi va sig'maguncha yozuvlar qisqartiriladi.
"""

import json

from .database import current_month, month_bounds

STATE_LIMIT = 1024


def format_uzs(amount):
    return f"{int(amount):,}".replace(",", " ")


def _totals(conn, client_id, user_id, month=None):
    sql = (
        "SELECT "
        " COALESCE(SUM(CASE WHEN kind='income' THEN amount END), 0) AS income, "
        " COALESCE(SUM(CASE WHEN kind='expense' THEN amount END), 0) AS expense, "
        " COUNT(*) AS n "
        "FROM acc_transactions "
        "WHERE client_id=? AND user_id=? AND deleted_at IS NULL"
    )
    params = [client_id, user_id]
    if month:
        start, end = month_bounds(month)
        sql += " AND occurred_at >= ? AND occurred_at < ?"
        params.extend([start, end])
    row = conn.execute(sql, params).fetchone()
    return int(row["income"]), int(row["expense"]), int(row["n"])


def opening_balance(conn, client_id, user_id):
    row = conn.execute(
        "SELECT COALESCE(SUM(opening_balance), 0) AS total FROM acc_accounts "
        "WHERE client_id=? AND user_id=?",
        (client_id, user_id),
    ).fetchone()
    return int(row["total"])


def summary(conn, client_id, user_id, month=None):
    """Oy bo'yicha kirim/chiqim + umumiy balans (barcha vaqt)."""
    month = month or current_month()
    income, expense, count = _totals(conn, client_id, user_id, month)
    all_income, all_expense, _ = _totals(conn, client_id, user_id, None)
    balance = opening_balance(conn, client_id, user_id) + all_income - all_expense
    return {
        "month": month,
        "income": income,
        "expense": expense,
        "profit": income - expense,
        "count": count,
        "balance": balance,
        "currency": "UZS",
    }


def by_category(conn, client_id, user_id, month=None, kind="expense", limit=5):
    month = month or current_month()
    start, end = month_bounds(month)
    rows = conn.execute(
        "SELECT COALESCE(c.name, 'boshqa') AS name, COALESCE(c.emoji, '') AS emoji, "
        " SUM(t.amount) AS total, COUNT(*) AS n "
        "FROM acc_transactions t "
        "LEFT JOIN acc_categories c ON c.id = t.category_id "
        "WHERE t.client_id=? AND t.user_id=? AND t.deleted_at IS NULL AND t.kind=? "
        " AND t.occurred_at >= ? AND t.occurred_at < ? "
        "GROUP BY c.id ORDER BY total DESC LIMIT ?",
        (client_id, user_id, kind, start, end, int(limit)),
    ).fetchall()
    return [dict(row) for row in rows]


def monthly_totals(conn, client_id, user_id, months=6):
    rows = conn.execute(
        "SELECT substr(occurred_at, 1, 7) AS month, "
        " COALESCE(SUM(CASE WHEN kind='income' THEN amount END), 0) AS income, "
        " COALESCE(SUM(CASE WHEN kind='expense' THEN amount END), 0) AS expense "
        "FROM acc_transactions "
        "WHERE client_id=? AND user_id=? AND deleted_at IS NULL "
        "GROUP BY month ORDER BY month DESC LIMIT ?",
        (client_id, user_id, int(months)),
    ).fetchall()
    return [dict(row) for row in reversed(rows)]


def compact_state(conn, client_id, user_id, month=None, tx_limit=5):
    """Widget uchun JSON matn; natija har doim STATE_LIMIT baytdan kichik."""
    month = month or current_month()
    info = summary(conn, client_id, user_id, month)
    rows = conn.execute(
        "SELECT t.kind, t.amount, COALESCE(c.name, 'boshqa') AS category "
        "FROM acc_transactions t LEFT JOIN acc_categories c ON c.id = t.category_id "
        "WHERE t.client_id=? AND t.user_id=? AND t.deleted_at IS NULL "
        "ORDER BY t.occurred_at DESC, t.id DESC LIMIT ?",
        (client_id, user_id, int(tx_limit)),
    ).fetchall()

    items = [[row["kind"][0], int(row["amount"]), row["category"][:12]] for row in rows]
    while True:
        payload = {
            "v": 1,
            "m": info["month"],
            "cur": "UZS",
            "bal": info["balance"],
            "inc": info["income"],
            "exp": info["expense"],
            "n": info["count"],
            "tx": items,
        }
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(text.encode("utf-8")) <= STATE_LIMIT:
            return text
        if not items:
            raise ValueError("Widget holati 1024 baytga sig'madi")
        items = items[:-1]
