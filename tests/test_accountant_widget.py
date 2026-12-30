# -*- coding: utf-8 -*-
"""Shaxsiy Hisobchi — widget va handler testlari (tarmoqsiz, FakeBot)."""

import json
import os
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from modules.accountant import register
from modules.accountant.handlers import MENU_BUTTON, widget  # noqa: E402
from modules.accountant.reports import STATE_LIMIT  # noqa: E402

class WidgetRejected(Exception):
    error_code = 400


CLIENT = 42
USER = 1001


class FakeBot:
    def __init__(self):
        self.sent = []
        self.answered = []
        self.edited = []
        self.message_handlers = []
        self.widget_handlers = []
        self.commands = None
        self.fail_widget = None

    def set_my_commands(self, commands):
        self.commands = commands

    def message_handler(self, **kwargs):
        def decorator(function):
            self.message_handlers.append((kwargs, function))
            return function

        return decorator

    def widget_query_handler(self, func=None, **kwargs):
        def decorator(function):
            self.widget_handlers.append((kwargs, function))
            return function

        return decorator

    def send_widget(self, chat_id, html, **kwargs):
        if self.fail_widget is not None:
            raise self.fail_widget
        self.sent.append(("widget", chat_id, html, kwargs))
        return SimpleNamespace(message_id=99)

    def edit_message_widget_data(self, **kwargs):
        self.edited.append(kwargs)
        return True

    def answer_widget_query(self, query_id, data=None):
        self.answered.append((query_id, data))
        return True

    def reply_to(self, message, text, **kwargs):
        self.sent.append(("reply", message.chat.id, text))
        return None

    def send_message(self, chat_id, text, **kwargs):
        self.sent.append(("msg", chat_id, text, kwargs))
        return None


def make_message(text, message_id=1, user_id=USER, chat_id=USER):
    return SimpleNamespace(
        text=text,
        message_id=message_id,
        from_user=SimpleNamespace(id=user_id),
        chat=SimpleNamespace(id=chat_id, type="private"),
    )


def make_query(data, query_id="q1", user_id=USER, chat_id=USER):
    return SimpleNamespace(
        id=query_id,
        data=data,
        from_user=SimpleNamespace(id=user_id),
        message=SimpleNamespace(chat=SimpleNamespace(id=chat_id)),
    )


class WidgetTests(unittest.TestCase):
    def test_html_within_telegram_limits(self):
        info = widget.validate()
        self.assertLessEqual(info["raw"], 32768)
        self.assertLessEqual(info["zlib"], 4096)

    def test_html_has_no_external_resources(self):
        html = widget.load_html()
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("<script src", html)
        self.assertNotIn("<link", html)

    def test_caption_contains_numbers(self):
        caption = widget.caption_from_state('{"bal":1234500,"inc":3000000,"exp":1765500}')
        self.assertIn("1 234 500", caption)


class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "accountant.db")
        self.bot = FakeBot()
        self.acc = register(self.bot, CLIENT, self.db_path)

    def tearDown(self):
        self.acc.conn.close()
        self.tmp.cleanup()

    def text_handler(self):
        return [fn for kwargs, fn in self.bot.message_handlers
                if kwargs.get("content_types") == ["text"]][0]

    def query_handler(self):
        return self.bot.widget_handlers[0][1]

    def test_register_without_widget_api(self):
        class OldBot:
            """telebot 4.33 kabi: widget API yo'q."""

        self.assertIsNone(register(OldBot(), CLIENT, self.db_path))

    def test_handler_works_from_other_thread(self):
        """Telegram handler'ni alohida thread'da chaqiradi — sqlite ulanish ham."""
        errors = []

        def run():
            try:
                self.text_handler()(make_message("50 000 taksi"))
            except Exception as error:  # noqa: BLE001
                errors.append(error)

        worker = threading.Thread(target=run)
        worker.start()
        worker.join(15)
        self.assertEqual(errors, [])
        rows = self.acc.conn.execute(
            "SELECT amount FROM acc_transactions"
        ).fetchall()
        self.assertEqual([row[0] for row in rows], [50000])

    def test_widget_rejected_falls_back_to_text(self):
        self.bot.fail_widget = WidgetRejected(
            "Bad Request: INPUT_MEDIA_WIDGET_NOT_ALLOWED"
        )
        self.acc.dashboard(make_message("/hisob"))
        self.assertEqual([item[0] for item in self.bot.sent], ["reply"])
        self.assertIn("Balans", self.bot.sent[0][2])
        self.assertFalse(self.acc.widget_ok)

        # Keyingi safar widget API umuman chaqirilmaydi.
        self.bot.sent.clear()
        self.acc.dashboard(make_message("/hisob"))
        self.assertEqual([item[0] for item in self.bot.sent], ["reply"])

    def test_report_text_lists_recent_entries(self):
        self.acc.on_text(make_message("50 000 taksi"))
        text = self.acc._report_text(USER)
        self.assertIn("Chiqim", text)
        self.assertIn("taksi", text)

    def test_register_sets_command_menu(self):
        names = [command.command for command in self.bot.commands]
        self.assertEqual(names, ["hisob", "balans", "ochir"])

    def test_menu_button_opens_dashboard(self):
        self.text_handler()(make_message(MENU_BUTTON))
        self.assertEqual(self.bot.sent[0][0], "widget")
        count = self.acc.conn.execute(
            "SELECT COUNT(*) FROM acc_transactions"
        ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_dashboard_sends_widget(self):
        self.acc.dashboard(make_message("/hisob"))
        kind, chat_id, html, kwargs = self.bot.sent[0]
        self.assertEqual(kind, "widget")
        self.assertEqual(chat_id, USER)
        self.assertTrue(kwargs["allow_queries"])
        self.assertLessEqual(len(kwargs["chat_data"].encode()), STATE_LIMIT)
        self.assertEqual(self.acc.dashboard_msg[USER], 99)

    def test_text_expense(self):
        self.text_handler()(make_message("50 000 taksi"))
        rows = self.acc.conn.execute("SELECT amount, kind FROM acc_transactions").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["amount"], 50000)
        self.assertEqual(rows[0]["kind"], "expense")
        self.assertIn("Chiqim", self.bot.sent[-1][2])

    def test_text_income(self):
        self.text_handler()(make_message("+3 000 000 oylik"))
        row = self.acc.conn.execute("SELECT amount, kind FROM acc_transactions").fetchone()
        self.assertEqual(row["amount"], 3000000)
        self.assertEqual(row["kind"], "income")

    def test_text_duplicate_message_ignored(self):
        handler = self.text_handler()
        handler(make_message("10 000 taksi", message_id=7))
        handler(make_message("10 000 taksi", message_id=7))
        count = self.acc.conn.execute("SELECT COUNT(*) c FROM acc_transactions").fetchone()["c"]
        self.assertEqual(count, 1)

    def test_text_unparsable(self):
        self.text_handler()(make_message("salom"))
        self.assertIn("Tushunmadim", self.bot.sent[-1][2])

    def test_text_rate_limited(self):
        handler = self.text_handler()
        for i in range(25):
            handler(make_message(f"1 000 taksi {i}", message_id=i + 1))
        self.assertIn("Juda tez", self.bot.sent[-1][2])

    def test_query_refresh_returns_state(self):
        self.query_handler()(make_query("r"))
        query_id, data = self.bot.answered[-1]
        self.assertEqual(query_id, "q1")
        self.assertEqual(json.loads(data)["v"], 1)

    def test_query_add_prompts_in_chat(self):
        self.query_handler()(make_query("a:i"))
        self.assertIn(USER, self.acc.pending)
        self.assertEqual(self.acc.pending[USER][0], "income")
        self.assertEqual(self.bot.answered[-1], ("q1", '{"ask": "income"}'))
        self.assertTrue(any(item[0] == "msg" for item in self.bot.sent))

    def test_query_history_within_answer_limit(self):
        for i in range(12):
            self.text_handler()(make_message(f"{1000 + i} taksi", message_id=100 + i))
        self.query_handler()(make_query("h:0", query_id="q2"))
        _, data = self.bot.answered[-1]
        self.assertLessEqual(len(data.encode("utf-8")), 1024)
        payload = json.loads(data)
        self.assertLessEqual(len(payload["p"]), 8)
        self.assertEqual(payload["more"], 1)

    def test_query_report(self):
        self.text_handler()(make_message("40 000 transport"))
        self.query_handler()(make_query("rep", query_id="q3"))
        payload = json.loads(self.bot.answered[-1][1])
        self.assertEqual(payload["e"], 40000)
        self.assertEqual(payload["c"][0][0], "transport")

    def test_query_invalid_data_rejected(self):
        self.query_handler()(make_query("drop table"))
        self.assertEqual(self.bot.answered[-1], ("q1", None))

    def test_query_delete(self):
        self.text_handler()(make_message("10 000 taksi"))
        tx_id = self.acc.conn.execute("SELECT id FROM acc_transactions").fetchone()["id"]
        self.query_handler()(make_query(f"d:{tx_id}", query_id="q4"))
        row = self.acc.conn.execute("SELECT deleted_at FROM acc_transactions").fetchone()
        self.assertIsNotNone(row["deleted_at"])

    def test_query_ai_without_ai_call(self):
        self.query_handler()(make_query("ai", query_id="q5"))
        self.assertEqual(self.bot.answered[-1], ("q5", "Tahlil tayyorlanmoqda…"))

    def test_other_user_isolated(self):
        self.text_handler()(make_message("500 000 oylik"))
        self.query_handler()(make_query("r", query_id="q6", user_id=5555, chat_id=5555))
        payload = json.loads(self.bot.answered[-1][1])
        self.assertEqual(payload["bal"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
