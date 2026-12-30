# -*- coding: utf-8 -*-
"""Shaxsiy Hisobchi — birlik testlari (tarmoqsiz, Telegram'siz)."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from modules.accountant import (  # noqa: E402
    add_transaction,
    audit_log,
    compact_state,
    connect,
    delete_transaction,
    edit_transaction,
    init_schema,
    list_transactions,
    parse_amount,
    summary,
)
from modules.accountant.reports import STATE_LIMIT, by_category  # noqa: E402

CLIENT = 101
USER = 555
OTHER_USER = 777


class AccountantTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "accountant.db")
        self.conn = connect(self.db_path)
        init_schema(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()


class SchemaTests(AccountantTestBase):
    def test_tables_created(self):
        names = {
            row["name"]
            for row in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in (
            "acc_users",
            "acc_accounts",
            "acc_categories",
            "acc_transactions",
            "acc_budgets",
            "acc_audit",
        ):
            self.assertIn(table, names)

    def test_init_schema_idempotent(self):
        init_schema(self.conn)
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone()[0], 1)


class TransactionTests(AccountantTestBase):
    def test_income_recorded(self):
        result = add_transaction(self.conn, CLIENT, USER, "income", 500000, "loyiha", "sayt")
        self.assertTrue(result["created"])
        row = list_transactions(self.conn, CLIENT, USER)[0]
        self.assertEqual(row["kind"], "income")
        self.assertEqual(row["amount"], 500000)
        self.assertEqual(row["note"], "sayt")
        self.assertEqual(row["category"], "loyiha")

    def test_expense_recorded(self):
        add_transaction(self.conn, CLIENT, USER, "expense", 45000, "oziq-ovqat")
        row = list_transactions(self.conn, CLIENT, USER)[0]
        self.assertEqual(row["amount"], 45000)
        self.assertEqual(row["kind"], "expense")

    def test_balance_calculation(self):
        add_transaction(self.conn, CLIENT, USER, "income", 3_000_000, "ish haqi")
        add_transaction(self.conn, CLIENT, USER, "expense", 1_200_000, "ijara")
        add_transaction(self.conn, CLIENT, USER, "expense", 500_000, "oziq-ovqat")
        info = summary(self.conn, CLIENT, USER)
        self.assertEqual(info["income"], 3_000_000)
        self.assertEqual(info["expense"], 1_700_000)
        self.assertEqual(info["balance"], 1_300_000)
        self.assertEqual(info["count"], 3)

    def test_month_filter(self):
        add_transaction(
            self.conn, CLIENT, USER, "income", 100000, "loyiha", occurred_at="2026-11-05T10:00:00"
        )
        add_transaction(
            self.conn, CLIENT, USER, "income", 200000, "loyiha", occurred_at="2026-12-05T10:00:00"
        )
        self.assertEqual(summary(self.conn, CLIENT, USER, "2026-12")["income"], 200000)
        self.assertEqual(summary(self.conn, CLIENT, USER, "2026-11")["income"], 100000)
        # balans barcha oylar bo'yicha
        self.assertEqual(summary(self.conn, CLIENT, USER, "2026-12")["balance"], 300000)

    def test_by_category(self):
        add_transaction(self.conn, CLIENT, USER, "expense", 40000, "transport")
        add_transaction(self.conn, CLIENT, USER, "expense", 60000, "transport")
        add_transaction(self.conn, CLIENT, USER, "expense", 10000, "oziq-ovqat")
        rows = by_category(self.conn, CLIENT, USER)
        self.assertEqual(rows[0]["name"], "transport")
        self.assertEqual(rows[0]["total"], 100000)


class IsolationTests(AccountantTestBase):
    def test_users_cannot_see_each_other(self):
        add_transaction(self.conn, CLIENT, USER, "income", 900000)
        self.assertEqual(list_transactions(self.conn, CLIENT, OTHER_USER), [])
        self.assertEqual(summary(self.conn, CLIENT, OTHER_USER)["balance"], 0)

    def test_users_cannot_edit_or_delete_others(self):
        tx = add_transaction(self.conn, CLIENT, USER, "income", 900000)
        with self.assertRaises(ValueError):
            edit_transaction(self.conn, CLIENT, OTHER_USER, tx["id"], amount=1)
        with self.assertRaises(ValueError):
            delete_transaction(self.conn, CLIENT, OTHER_USER, tx["id"])
        self.assertEqual(list_transactions(self.conn, CLIENT, USER)[0]["amount"], 900000)

    def test_clients_isolated(self):
        add_transaction(self.conn, CLIENT, USER, "income", 700000)
        self.assertEqual(list_transactions(self.conn, 999, USER), [])


class DuplicateTests(AccountantTestBase):
    def test_same_request_key_creates_once(self):
        first = add_transaction(
            self.conn, CLIENT, USER, "income", 250000, request_key="wq-1"
        )
        second = add_transaction(
            self.conn, CLIENT, USER, "income", 250000, request_key="wq-1"
        )
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(list_transactions(self.conn, CLIENT, USER)), 1)

    def test_different_request_keys_both_created(self):
        add_transaction(self.conn, CLIENT, USER, "income", 1000, request_key="a")
        add_transaction(self.conn, CLIENT, USER, "income", 1000, request_key="b")
        self.assertEqual(len(list_transactions(self.conn, CLIENT, USER)), 2)


class ValidationTests(AccountantTestBase):
    def test_invalid_amounts_rejected(self):
        for bad in (0, -5, 1.5, "12.5", "abc", "", None, True, 10**15):
            with self.assertRaises(ValueError, msg=f"qabul qilindi: {bad!r}"):
                parse_amount(bad)

    def test_amount_string_with_spaces(self):
        self.assertEqual(parse_amount("1 500 000"), 1_500_000)

    def test_invalid_kind_rejected(self):
        with self.assertRaises(ValueError):
            add_transaction(self.conn, CLIENT, USER, "transfer", 1000)

    def test_long_note_rejected(self):
        with self.assertRaises(ValueError):
            add_transaction(self.conn, CLIENT, USER, "income", 1000, note="x" * 201)

    def test_invalid_month_rejected(self):
        with self.assertRaises(ValueError):
            summary(self.conn, CLIENT, USER, "2026-13")


class AuditTests(AccountantTestBase):
    def test_edit_and_delete_logged(self):
        tx = add_transaction(self.conn, CLIENT, USER, "income", 100000, "loyiha")
        edit_transaction(self.conn, CLIENT, USER, tx["id"], amount=150000)
        delete_transaction(self.conn, CLIENT, USER, tx["id"])
        actions = [row["action"] for row in audit_log(self.conn, CLIENT, USER, tx["id"])]
        self.assertEqual(actions, ["create", "update", "delete"])
        self.assertEqual(list_transactions(self.conn, CLIENT, USER), [])

    def test_soft_delete_keeps_row(self):
        tx = add_transaction(self.conn, CLIENT, USER, "income", 100000)
        delete_transaction(self.conn, CLIENT, USER, tx["id"])
        row = self.conn.execute(
            "SELECT deleted_at FROM acc_transactions WHERE id=?", (tx["id"],)
        ).fetchone()
        self.assertIsNotNone(row["deleted_at"])


class WidgetStateTests(AccountantTestBase):
    def test_state_within_limit(self):
        for i in range(12):
            add_transaction(self.conn, CLIENT, USER, "expense", 10000 + i, "juda-uzun-kategoriya")
        state = compact_state(self.conn, CLIENT, USER)
        self.assertLessEqual(len(state.encode("utf-8")), STATE_LIMIT)
        payload = json.loads(state)
        self.assertEqual(payload["v"], 1)
        self.assertEqual(payload["n"], 12)
        self.assertLessEqual(len(payload["tx"]), 5)

    def test_empty_state(self):
        payload = json.loads(compact_state(self.conn, CLIENT, USER))
        self.assertEqual(payload["bal"], 0)
        self.assertEqual(payload["tx"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
