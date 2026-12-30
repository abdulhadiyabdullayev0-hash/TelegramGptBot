# -*- coding: utf-8 -*-
"""Shaxsiy Hisobchi — ALTRON platformasiga ulanadigan izolyatsiyalangan modul.

Modul Telegram'ni bilmaydi: faqat (client_id, user_id) bilan ishlaydi, shuning
uchun uni asosiy botga ham, mijoz botiga ham bir xil ulash mumkin.
"""

from .database import connect, init_schema, write_tx, current_month, month_bounds, now_iso
from .transactions import (
    KINDS,
    add_transaction,
    audit_log,
    clean_note,
    delete_transaction,
    edit_transaction,
    ensure_user,
    get_transaction,
    list_transactions,
    parse_amount,
)
from .reports import by_category, compact_state, format_uzs, monthly_totals, summary

__all__ = [
    "connect",
    "init_schema",
    "write_tx",
    "current_month",
    "month_bounds",
    "now_iso",
    "KINDS",
    "add_transaction",
    "audit_log",
    "clean_note",
    "delete_transaction",
    "edit_transaction",
    "ensure_user",
    "get_transaction",
    "list_transactions",
    "parse_amount",
    "by_category",
    "compact_state",
    "format_uzs",
    "monthly_totals",
    "summary",
]
