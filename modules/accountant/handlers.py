# -*- coding: utf-8 -*-
"""Shaxsiy Hisobchi — Telegram handlerlari.

Widget faqat ko'rsatadi va 64 baytgacha so'rov yuboradi; summa kiritish esa
chat orqali bo'ladi (widgetda input maydoni yo'q). Barcha yozuvlar
(client_id, user_id) bilan chegaralangan, user_id faqat Telegram'dan olinadi.
"""

import json
import re
import threading
import time
from collections import deque

from . import database, reports, transactions, widget

PENDING_TTL = 600
RATE_WINDOW = 60
RATE_MAX = 20
HISTORY_PAGE = 8
MAX_ANSWER = 1024
MENU_BUTTON = "📊 Hisob"
COMMANDS = (
    ("hisob", "Hisob va balans"),
    ("balans", "Balansni ko'rish"),
    ("ochir", "Oxirgi yozuvni o'chirish"),
)

QUERY_RE = re.compile(r"^(r|rep|ai|a:[ie]|h:\d{1,4}|d:\d{1,12})$")
NUMBER_RE = re.compile(r"(\d[\d\s.,]*)")


def _clip(text, limit=MAX_ANSWER):
    raw = str(text).encode("utf-8")
    if len(raw) <= limit:
        return str(text)
    return raw[:limit].decode("utf-8", "ignore")


def normalize_number(raw):
    text = str(raw or "").strip().replace("\u00a0", "").replace(" ", "")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", text):
        return re.sub(r"[.,]", "", text)
    if re.fullmatch(r"\d+", text):
        return text
    raise ValueError("summani to'g'ri yozing (masalan: 50 000)")


def parse_entry(text, default_kind="expense"):
    """«+3 000 000 oylik» / «50 000 taksi» -> {kind, amount, note}."""
    raw = " ".join(str(text or "").split())
    if not raw:
        raise ValueError("bo'sh xabar")
    kind = default_kind
    if raw[0] in "+＋":
        kind, raw = "income", raw[1:].strip()
    elif raw[0] in "-−–—":
        kind, raw = "expense", raw[1:].strip()
    match = NUMBER_RE.search(raw)
    if not match:
        raise ValueError("summani topmadim")
    amount = transactions.parse_amount(normalize_number(match.group(1)))
    note = (raw[: match.start()] + " " + raw[match.end():]).strip(" ,.;:-")
    return {"kind": kind, "amount": amount, "note": note[:transactions.MAX_NOTE]}


def _fmt(amount):
    return f"{int(amount):,}".replace(",", " ")


class Accountant:
    def __init__(self, bot, client_id, db_path, ai_call=None):
        self.bot = bot
        self.client_id = int(client_id)
        self.db_path = db_path
        self._local = threading.local()
        database.init_schema(self.conn)
        self.ai_call = ai_call
        self.widget_ok = True
        self.lock = threading.Lock()
        self.pending = {}
        self.dashboard_msg = {}
        self.hits = {}

    @property
    def conn(self):
        """Thread'ga xos ulanish.

        Telegram handlerni alohida thread'da chaqiradi, sqlite3 esa ulanishni
        yaratgan thread'dan boshqasida ishlatishga ruxsat bermaydi.
        """
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = database.connect(self.db_path)
            database.init_schema(conn)
            self._local.conn = conn
        return conn

    # ---------------------------------------------------------------- helpers
    def _rate_ok(self, user_id):
        now = time.time()
        with self.lock:
            hits = self.hits.setdefault(user_id, deque())
            while hits and now - hits[0] > RATE_WINDOW:
                hits.popleft()
            if len(hits) >= RATE_MAX:
                return False
            hits.append(now)
            return True

    def _state(self, user_id):
        return reports.compact_state(self.conn, self.client_id, user_id)

    def _category_for(self, user_id, kind, note):
        rows = self.conn.execute(
            "SELECT name FROM acc_categories WHERE client_id=? AND user_id=? AND kind=?",
            (self.client_id, user_id, kind),
        ).fetchall()
        lowered = note.lower().replace("'", "").replace("`", "")
        for row in rows:
            key = row["name"].lower().replace("'", "").replace("`", "")
            if key and key in lowered:
                return row["name"]
        return "boshqa"

    def _widget_failed(self, action, error):
        """400 — bot widget yubora olmaydi (masalan, guruh yoki ruxsat yo'q)."""
        if getattr(error, "error_code", None) == 400:
            self.widget_ok = False
        print(
            f"Hisobchi widget {action}:",
            self.client_id, type(error).__name__, str(error)[:160],
        )

    def _report_text(self, user_id):
        info = reports.summary(self.conn, self.client_id, user_id)
        month = str(info["month"])
        label = f"{month[5:7]}.{month[0:4]}" if len(month) >= 7 else month
        lines = [
            f"📊 Hisob — {label}",
            "",
            f"💰 Balans: {_fmt(info['balance'])} so'm",
            f"▲ Kirim: {_fmt(info['income'])}",
            f"▼ Chiqim: {_fmt(info['expense'])}",
            f"Yozuvlar: {info['count']} ta",
        ]
        categories = reports.by_category(self.conn, self.client_id, user_id, limit=3)
        if categories:
            lines.append("")
            lines.append("Chiqim kategoriyalari:")
            for row in categories:
                lines.append(f"• {row['name']} — {_fmt(row['total'])}")
        rows = transactions.list_transactions(self.conn, self.client_id, user_id, limit=5)
        if rows:
            lines.append("")
            lines.append("Oxirgi yozuvlar:")
            for row in rows:
                sign = "+" if row["kind"] == "income" else "−"
                when = str(row.get("occurred_at") or "")
                day = f"{when[8:10]}.{when[5:7]} " if len(when) >= 10 else ""
                note = row.get("note") or row.get("category") or ""
                lines.append(f"• {day}{sign}{_fmt(row['amount'])} {note}"[:60])
        else:
            lines.append("")
            lines.append("Hozircha yozuv yo'q. «50 000 taksi» deb yozib ko'ring.")
        return "\n".join(lines)[:3900]

    def _refresh(self, chat_id, user_id, state=None):
        if not self.widget_ok:
            return
        message_id = self.dashboard_msg.get(chat_id)
        if not message_id:
            return
        state = state or self._state(user_id)
        try:
            widget.update_dashboard(self.bot, chat_id, message_id, state)
        except Exception as error:
            text = str(error).lower()
            if "not modified" in text:
                return
            self._widget_failed("yangilanmadi", error)
            self.dashboard_msg.pop(chat_id, None)

    def _answer(self, query_id, text):
        try:
            if text is None:
                self.bot.answer_widget_query(query_id)
            else:
                self.bot.answer_widget_query(query_id, _clip(text))
        except Exception as error:
            print("answerWidgetQuery xatosi:", self.client_id, type(error).__name__, error)

    # ------------------------------------------------------------- dashboard
    def dashboard(self, message):
        user_id = message.from_user.id
        chat_id = message.chat.id
        if self.widget_ok:
            try:
                sent = widget.send_dashboard(
                    self.bot, chat_id, self._state(user_id)
                )
                self.dashboard_msg[chat_id] = sent.message_id
                return
            except Exception as error:
                self._widget_failed("yuborilmadi", error)
        self.bot.reply_to(message, self._report_text(user_id))

    # ------------------------------------------------------------ transactions
    def _add(self, user_id, kind, amount, note, request_key=None):
        transactions.ensure_user(self.conn, self.client_id, user_id)
        category = self._category_for(user_id, kind, note)
        result = transactions.add_transaction(
            self.conn,
            self.client_id,
            user_id,
            kind,
            amount,
            category=category,
            note=note,
            request_key=request_key,
        )
        return result, category

    def on_text(self, message):
        user_id = message.from_user.id
        chat_id = message.chat.id
        text = (message.text or "").strip()
        if not text:
            return
        if text.startswith("/"):
            return
        if not self._rate_ok(user_id):
            self.bot.reply_to(message, "Juda tez yozyapsiz. Bir daqiqadan so'ng urinib ko'ring.")
            return

        pending = self.pending.pop(user_id, None)
        if pending and time.time() - pending[1] > PENDING_TTL:
            pending = None
        default_kind = pending[0] if pending else "expense"

        if text == MENU_BUTTON or text.lower() in ("hisob", "hisobot", "balans"):
            self.dashboard(message)
            return

        try:
            entry = parse_entry(text, default_kind)
        except ValueError as error:
            self.bot.reply_to(
                message,
                f"Tushunmadim: {error}.\n\n"
                "Misol: «50 000 taksi» yoki «+3 000 000 oylik».\n"
                "Hisobot: /hisob",
            )
            return

        try:
            result, category = self._add(
                user_id,
                entry["kind"],
                entry["amount"],
                entry["note"],
                request_key=f"m{message.message_id}",
            )
        except Exception as error:
            print("Hisobchi yozuv xatosi:", self.client_id, type(error).__name__, error)
            self.bot.reply_to(message, "Yozib bo'lmadi. Keyinroq urinib ko'ring.")
            return

        if not result["created"]:
            return

        info = reports.summary(self.conn, self.client_id, user_id)
        sign = "+" if entry["kind"] == "income" else "−"
        label = "Kirim" if entry["kind"] == "income" else "Chiqim"
        self.bot.reply_to(
            message,
            f"✅ {label}: {sign}{_fmt(entry['amount'])} so'm · {category}\n"
            f"Balans: {_fmt(info['balance'])} so'm",
        )
        self._refresh(chat_id, user_id)

    def on_voice(self, message):
        self.bot.reply_to(
            message,
            "Ovozli kiritish hozircha yo'q — summani yozib yuboring: «50 000 taksi».",
        )

    def delete_command(self, message):
        user_id = message.from_user.id
        parts = (message.text or "").split()
        if len(parts) < 2 or not parts[1].isdigit():
            self.bot.reply_to(message, "Foydalanish: /ochir 12 (yozuv raqami)")
            return
        try:
            transactions.delete_transaction(
                self.conn, self.client_id, user_id, int(parts[1])
            )
        except ValueError:
            self.bot.reply_to(message, "Bunday yozuv topilmadi.")
            return
        self.bot.reply_to(message, "🗑 O'chirildi.")
        self._refresh(message.chat.id, user_id)

    # ----------------------------------------------------------- widget query
    def on_query(self, query):
        user_id = query.from_user.id
        data = (query.data or "")[:64]
        chat_id = query.message.chat.id if getattr(query, "message", None) else user_id

        if not QUERY_RE.match(data):
            self._answer(query.id, None)
            return

        try:
            if data == "r":
                state = self._state(user_id)
                self._answer(query.id, state)
                self._refresh(chat_id, user_id, state)
            elif data in ("a:i", "a:e"):
                kind = "income" if data.endswith("i") else "expense"
                self.pending[user_id] = (kind, time.time())
                self._answer(query.id, json.dumps({"ask": kind}))
                self._ask_amount(chat_id, kind)
            elif data.startswith("h:"):
                self._answer(query.id, self._history_payload(user_id, int(data[2:])))
            elif data == "rep":
                self._answer(query.id, self._report_payload(user_id))
            elif data == "ai":
                self._answer(query.id, "Tahlil tayyorlanmoqda…")
                threading.Thread(
                    target=self._ai_analysis, args=(chat_id, user_id), daemon=True
                ).start()
            elif data.startswith("d:"):
                tx_id = int(data[2:])
                transactions.delete_transaction(self.conn, self.client_id, user_id, tx_id)
                self._answer(query.id, "O'chirildi")
                self._refresh(chat_id, user_id)
        except ValueError:
            self._answer(query.id, "Yozuv topilmadi")
        except Exception as error:
            print("Widget so'rov xatosi:", self.client_id, type(error).__name__, error)
            self._answer(query.id, "Xato yuz berdi")

    def _ask_amount(self, chat_id, kind):
        from telebot import types

        label = "Kirim" if kind == "income" else "Chiqim"
        self.bot.send_message(
            chat_id,
            f"{label} summasini yozing.\nMisol: 50 000 taksi",
            reply_markup=types.ForceReply(selective=True),
        )

    def _history_payload(self, user_id, page):
        page = max(0, int(page))
        rows = transactions.list_transactions(
            self.conn,
            self.client_id,
            user_id,
            limit=HISTORY_PAGE + 1,
            offset=page * HISTORY_PAGE,
        )
        more = len(rows) > HISTORY_PAGE
        items = []
        for row in rows[:HISTORY_PAGE]:
            stamp = (row["occurred_at"] or "")[8:10] + "." + (row["occurred_at"] or "")[5:7]
            items.append(
                [
                    row["kind"][0],
                    int(row["amount"]),
                    (row["category"] or "boshqa")[:14],
                    stamp,
                ]
            )
        while True:
            payload = json.dumps(
                {"p": items, "more": 1 if more else 0, "pg": page},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            if len(payload.encode("utf-8")) <= MAX_ANSWER or not items:
                return payload
            items = items[:-1]

    def _report_payload(self, user_id):
        month = database.current_month()
        info = reports.summary(self.conn, self.client_id, user_id, month)
        cats = reports.by_category(self.conn, self.client_id, user_id, month, "expense", 5)
        payload = {
            "m": month,
            "i": info["income"],
            "e": info["expense"],
            "c": [[item["name"][:14], int(item["total"])] for item in cats],
        }
        return _clip(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))

    def _ai_analysis(self, chat_id, user_id):
        if not self.ai_call:
            self.bot.send_message(chat_id, "AI tahlil bu botda sozlanmagan.")
            return
        info = reports.summary(self.conn, self.client_id, user_id)
        cats = reports.by_category(self.conn, self.client_id, user_id, kind="expense", limit=5)
        lines = [f"{item['name']}: {item['total']} so'm" for item in cats] or ["xarajat yo'q"]
        prompt = (
            "Sen shaxsiy hisobchisan. Foydalanuvchining moliyaviy holati:\n"
            f"Balans: {info['balance']} so'm\n"
            f"Shu oy kirim: {info['income']} so'm\n"
            f"Shu oy chiqim: {info['expense']} so'm\n"
            "Xarajatlar:\n" + "\n".join(lines) + "\n\n"
            "O'zbek tilida 4-6 jumla: qisqa xulosa, 2 ta aniq tavsiya. "
            "Faqat berilgan raqamlarga tayan, yangi raqam o'ylab topma."
        )
        try:
            text = self.ai_call(prompt)
        except Exception as error:
            print("Hisobchi AI xatosi:", self.client_id, type(error).__name__, error)
            self.bot.send_message(chat_id, "AI tahlil hozircha ishlamadi.")
            return
        if text:
            self.bot.send_message(chat_id, text[:3900])


def register(bot, client_id, db_path, ai_call=None):
    """Mijoz botiga hisobchini ulaydi. Handlerlar AI handlerdan oldin turadi."""
    if not hasattr(bot, "send_widget") or not hasattr(bot, "widget_query_handler"):
        print("Hisobchi: telebot 4.38+ kerak (widget API topilmadi), o'tkazib yuborildi")
        return None

    accountant = Accountant(bot, client_id, db_path, ai_call=ai_call)

    try:
        from telebot import types as tg_types

        bot.set_my_commands(
            [tg_types.BotCommand(name, desc) for name, desc in COMMANDS]
        )
    except Exception as error:
        print(
            "Hisobchi: buyruqlar menyusi o'rnatilmadi:",
            type(error).__name__,
            str(error)[:120],
        )

    @bot.message_handler(commands=["hisob", "balans"])
    def _dashboard_handler(message):
        accountant.dashboard(message)

    @bot.message_handler(commands=["ochir"])
    def _delete_handler(message):
        accountant.delete_command(message)

    @bot.message_handler(content_types=["text"])
    def _text_handler(message):
        accountant.on_text(message)

    @bot.message_handler(content_types=["voice"])
    def _voice_handler(message):
        accountant.on_voice(message)

    @bot.widget_query_handler(func=lambda query: True)
    def _query_handler(query):
        accountant.on_query(query)

    return accountant
