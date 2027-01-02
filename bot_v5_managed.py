import base64
import html
import io
import json
import os
import random
import re
import sqlite3
import string
import tempfile
import threading
import time
import unicodedata
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import requests
import telebot
from telebot import types
from openai import OpenAI
from cryptography.fernet import Fernet

from templates import TEMPLATES

try:
    from modules import accountant as accountant_module
except Exception as _accountant_error:  # modul bo'lmasa bot ishlashda davom etadi
    accountant_module = None
    print(
        "Hisobchi moduli yuklanmadi:",
        type(_accountant_error).__name__,
        str(_accountant_error)[:160],
        flush=True,
    )


# ==========================================
# 1. SOZLAMALAR
# ==========================================

BOT_TOKEN = os.getenv("BOT_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
MASTER_KEY = os.getenv("MASTER_KEY")

# Provayder env orqali almashtiriladi: OpenAI, Gemini, Groq, DeepSeek — hammasi
# OpenAI-mos API. Kalit tugasa faqat Railway o'zgaruvchilari yangilanadi.
BASE_URL = os.getenv("BASE_URL", "").strip()
MODEL = os.getenv("MODEL", "gpt-4o-mini")
# Ovoz transkripsiyasi alohida provayderda bo'lishi mumkin (masalan Groq Whisper).
STT_BASE_URL = os.getenv("STT_BASE_URL", "").strip()
STT_API_KEY = os.getenv("STT_API_KEY", "").strip()
STT_MODEL = os.getenv("STT_MODEL", "whisper-1").strip()
DB_NAME = os.getenv("DB_PATH", "altron.db")
ACCOUNTANT_DB = os.getenv("ACCOUNTANT_DB_PATH", "") or os.path.join(
    os.path.dirname(DB_NAME) or ".", "accountant.db"
)

_db_dir = os.path.dirname(DB_NAME)
if _db_dir:
    os.makedirs(_db_dir, exist_ok=True)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_PATH = os.path.join(BASE_DIR, "logo.jpg")

OWNER_MARKER = "[[OWNER]]"
RATE_LIMIT_COUNT = 10
RATE_LIMIT_SECONDS = 60
GREET_DEDUPE_SECONDS = 5
MAX_QUESTION_LENGTH = 2000
HISTORY_LIMIT = 10
HISTORY_KEEP = 40

TRIAL_DAYS = 7
PERIOD_DAYS = 30

# Toshkent vaqti (UTC+5, yozgi vaqtga o'tilmaydi).
TASHKENT_TZ = timezone(timedelta(hours=5))
REPORT_HOUR = 21

# Mini App manzili. altronai.uz asosiy domen.
WEBAPP_BASE = os.getenv("WEBAPP_BASE", "https://altronai.uz")
START_TS = time.time()

# Ovozli javob (TTS). edge-tts bepul, o'zbek ovozi bilan ishlaydi.
TTS_ENABLED = os.getenv("TTS_ENABLED", "1") != "0"
TTS_VOICE = os.getenv("TTS_VOICE", "uz-UZ-MadinaNeural")
TTS_VOICES = {"uz-UZ-MadinaNeural", "uz-UZ-SardorNeural"}
TTS_RATES = {"-20%", "-10%", "+0%", "+10%", "+20%"}

ADMIN_IDS = {
    int(item)
    for item in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",")
    if item.strip().isdigit()
}

# Tariflar: bit yoki cheksiz xabar. 0 = cheklanmagan.
MONTHLY_PRICE = 250000

# Faqat suiiste'molga qarshi yashirin chegara — mijozga ko'rsatilmaydi.
SAFETY_MESSAGE_CAP = 20000

PLANS = {
    "trial": {
        "title": "Sinov",
        "bots": 1,
        "messages": 100,
        "trial": True,
    },
    "standart": {
        "title": "Standart",
        "bots": 3,
        "messages": 0,
        "trial": False,
    },
}

# Eski nomlar bilan kelgan buyruqlar ishlamasin deb qolmaydi.
PLAN_ALIASES = {
    "start": "standart",
    "biznes": "standart",
    "custom": "standart",
}

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN topilmadi!")

if not MASTER_KEY:
    raise ValueError("MASTER_KEY topilmadi!")

try:
    cipher = Fernet(MASTER_KEY.encode())
except Exception:
    raise ValueError("MASTER_KEY formati noto'g'ri!")

main_bot = telebot.TeleBot(BOT_TOKEN, parse_mode="Markdown")


def md_escape(value):
    """Foydalanuvchi yozgan matnni Markdown uchun xavfsiz qiladi."""
    text = str(value or "")
    for char in ("_", "*", "`", "["):
        text = text.replace(char, "\\" + char)
    return text


def _plain_retry(func):
    """Markdown buzilsa, xabarni oddiy matn sifatida qayta yuboradi."""
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except telebot.apihelper.ApiTelegramException as error:
            if error.error_code == 400 and "parse entities" in str(error):
                kwargs["parse_mode"] = ""
                return func(*args, **kwargs)
            raise
    return wrapper


main_bot.send_message = _plain_retry(main_bot.send_message)
main_bot.reply_to = _plain_retry(main_bot.reply_to)
main_bot.edit_message_text = _plain_retry(main_bot.edit_message_text)

if not hasattr(main_bot, "managed_bot_handler"):
    raise RuntimeError(
        "pyTelegramBotAPI versiyasi eski. Yangilang: "
        "pip install -U 'pyTelegramBotAPI>=4.33'"
    )

manager_username_cache = None


def get_manager_username():
    """Asosiy (manager) botning username'i — havola uchun."""
    global manager_username_cache
    if manager_username_cache:
        return manager_username_cache
    username = os.getenv("MANAGER_USERNAME")
    if username:
        manager_username_cache = username.lstrip("@")
    else:
        manager_username_cache = main_bot.get_me().username
    return manager_username_cache


def slugify_bot_name(name, max_len=14):
    """Bot nomidan lotincha username bo'lagi yasaydi."""
    text = (name or "").strip().lower()
    for old, new in (
        ("o'", "o"), ("o‘", "o"), ("o`", "o"),
        ("g'", "g"), ("g‘", "g"),
        ("'", ""), ("‘", ""), ("`", ""),
    ):
        text = text.replace(old, new)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text[:max_len].strip("_") or "altron"


def make_suggested_username(bot_name, user_id):
    """Takrorlanmaydigan username: nom + tasodifiy raqamlar + 'bot'."""
    slug = slugify_bot_name(bot_name)
    tail = str(user_id % 100000).zfill(5)
    tail += "".join(random.choices(string.digits, k=4))
    return f"{slug}_{tail}bot"[:32]


def remove_create_button(user_id, message_id):
    """Yaratish tugmasini xabardan olib tashlaydi (qayta bosilmasin)."""
    if not message_id:
        return
    try:
        main_bot.edit_message_reply_markup(user_id, message_id)
    except Exception as error:
        print("Tugmani olib tashlashda xatolik:", error)


def make_create_url(bot_name, user_id):
    """Managed-bot yaratish havolasi (username har safar yangi)."""
    manager_username = get_manager_username()
    suggested_username = make_suggested_username(bot_name, user_id)
    return (
        f"https://t.me/newbot/{manager_username}/"
        f"{suggested_username}?name={quote_plus(bot_name)}"
    )


def send_create_link(chat_id, user_id, reply_message=None, retry=False):
    """Bot yaratish havolasini yuboradi va holatni yangilaydi."""
    state = user_states.get(user_id)
    if not state:
        return
    bot_name = state.get("bot_name", "Mening AI botim")
    try:
        create_url = make_create_url(bot_name, user_id)
    except Exception as error:
        print("Manager username olishda xatolik:", error)
        text = "Hozir havolani tayyorlab bo'lmadi. Bir oz kutib, qaytadan yozing."
        if reply_message is not None:
            main_bot.reply_to(reply_message, text)
        else:
            main_bot.send_message(chat_id, text)
        return

    if retry:
        # Eski havoladagi tugma ishlamasin.
        remove_create_button(user_id, state.get("create_message_id"))

    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton(
        "🤖 Botni yaratish", url=create_url
    ))
    total = creation_total(state.get("bot_type"))
    if retry:
        text = (
            "🔗 **Yangi havola tayyor**\n\n"
            "Oldingi username band bo'ldi — bu yangi havola. "
            "Pastdagi tugmani bosing."
        )
    else:
        text = (
            f"🔗 **{total}/{total} · Havola**\n\n"
            "Pastdagi tugmani bosing — Telegram bot uchun username va nomni "
            "taklif qiladi, siz tasdiqlaysiz.\n\n"
            "Token qo'lda ko'chirish shart emas: tasdiqdan keyin bot "
            "avtomatik qo'shiladi."
        )
    state["step"] = "managed_bot_wait"
    if reply_message is not None:
        sent = main_bot.reply_to(
            reply_message, text, reply_markup=keyboard
        )
    else:
        sent = main_bot.send_message(chat_id, text, reply_markup=keyboard)
    state["create_message_id"] = sent.message_id


user_states = {}
running_bots = set()
bot_instances = {}
bots_lock = threading.Lock()


# ==========================================
# 2. BOT TURLARI
# ==========================================

COMMON_RULES = (
    "Foydalanuvchiga u yozgan tilda javob bering. "
    "Aniq, odobli va foydali bo'ling. "
    "Bilmagan ma'lumotni o'ylab topmang: bilmasangiz, "
    "buni ochiq ayting va biznes egasiga murojaat qilishni tavsiya qiling."
)

BOT_TYPES = {
    "faq": {
        "title": "💬 Mijozlarga yordam (FAQ)",
        "button": "💬 Mijozlarga yordam — savollarga javob",
        "ask": (
            "Biznesingiz haqida yozing: nima bilan shug'ullanasiz, "
            "ish vaqti, manzil, aloqa, narxlar va tez-tez beriladigan "
            "savollar bilan javoblari."
        ),
        "welcome": (
            "Assalomu alaykum! 👋\n"
            "{name} yordamchisiga xush kelibsiz.\n\n"
            "Savolingizni bemalol yozing — ish vaqti, narxlar, manzil "
            "yoki xizmatlar haqida bir necha soniyada javob beraman."
        ),
        "prompt": (
            "Siz {name} kompaniyasining mijozlarga yordam beruvchi "
            "assistentisiz.\n"
            "Faqat quyidagi biznes ma'lumotlariga tayanib javob bering:\n"
            "{description}\n\n"
            "Mijoz savoli ma'lumotlarda bo'lmasa, uydirmang va "
            "operator bilan bog'lanishni tavsiya qiling. "
            "Javoblar qisqa va tushunarli bo'lsin.\n"
        ),
        "notify": True,
        "tokens": 600,
    },
    "custom": {
        "title": "🧠 Maxsus bot",
        "button": "🧠 Maxsus bot — o'zingiz yozasiz",
        "ask": (
            "Bot nima ish bajarishi kerak?\n"
            "Biznesingiz va xizmatlaringiz haqida yozing."
        ),
        "welcome": (
            "Assalomu alaykum! 👋\n"
            "{name} botiga xush kelibsiz.\n\n"
            "Savolingizni yozing — bir necha soniyada javob beraman."
        ),
        "prompt": (
            "Siz {name} nomli biznes yordamchisisiz.\n"
            "Biznes haqida ma'lumot: {description}\n"
        ),
        "notify": True,
        "tokens": 700,
    },
    "hisobchi": {
        "title": "🧾 Shaxsiy hisobchi",
        "button": "🧾 Shaxsiy hisobchi — kirim/chiqim",
        "ask": (
            "Bu bot shaxsiy hisobchi: kirim va chiqimni yozib boradi.\n"
            "Tavsif kerak emas — bot darhol tayyor bo'ladi."
        ),
        "description": (
            "Shaxsiy hisobchi: kirim va chiqimlarni yozib boradi, "
            "oylik hisobot va AI tahlil beradi."
        ),
        "skip_description": True,
        "welcome": (
            "Assalomu alaykum! 👋\n"
            "{name} — shaxsiy hisobchingiz.\n\n"
            "Summani yozing: «50 000 taksi» yoki «+3 000 000 oylik».\n"
            "Hisobot va jadval: /hisob"
        ),
        "prompt": (
            "Siz {name} — shaxsiy hisobchi botisiz. Foydalanuvchi kirim va "
            "chiqimlarini yozib boradi.\nBiznes ma'lumoti: {description}\n"
        ),
        "notify": False,
        "tokens": 400,
    },
}

DEFAULT_TYPE = "custom"


def get_type(type_key):
    return BOT_TYPES.get(type_key) or BOT_TYPES[DEFAULT_TYPE]


OWNER_RULES = (
    "\nAgar mijoz buyurtma bermoqchi, joy band qilmoqchi, biznes egasi "
    "bilan bog'lanishni so'rasa yoki savoliga ma'lumotlar asosida javob "
    "bera olmasangiz, javobingiz oxirida " + OWNER_MARKER + " belgisini "
    "yozing (mijoz bu belgini ko'rmaydi). Shunda mijozga uning so'rovi "
    "biznes egasiga yuborilganini va tez orada aloqaga chiqishlarini "
    "ayting. Boshqa holatlarda bu belgini yozmang.\n"
)


LEAD_RULES = (
    "\nBuyurtma qabul qilish: agar mijoz biror narsa buyurtma bermoqchi, "
    "joy band qilmoqchi yoki xizmatga yozilmoqchi bo'lsa, avval ismini, "
    "telefon raqamini va buyurtma tafsilotlarini (nima, qachon, qancha) "
    "so'rab oling. Hammasi aniq bo'lgach save_lead funksiyasini chaqiring. "
    "Funksiya bajarilgach, mijozga buyurtmasi qabul qilinganini va biznes "
    "egasi tez orada bog'lanishini qisqa tasdiqlang. Ma'lumot to'liq "
    "bo'lmasa funksiyani chaqirmang — savol bering. Oddiy savol-javobda "
    "bu funksiyani chaqirmang.\n"
)

LEAD_TOOL = {
    "type": "function",
    "function": {
        "name": "save_lead",
        "description": (
            "Mijozning buyurtmasi, bron qilishi yoki xizmatga yozilishini "
            "biznes egasiga yuboradi. Mijoz ismi, telefoni va tafsilotlar "
            "aniq bo'lgandagina chaqiriladi."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Mijozning ismi"
                },
                "phone": {
                    "type": "string",
                    "description": "Mijozning telefon raqami"
                },
                "details": {
                    "type": "string",
                    "description": (
                        "Nima buyurtma qilmoqchi: mahsulot yoki xizmat, "
                        "vaqti, soni va boshqa tafsilotlar"
                    )
                },
            },
            "required": ["name", "phone", "details"],
        },
    },
}


PLACEHOLDER_RULES = (
    "\nMatnda kvadrat qavs ichida qolgan [ ] joylar biznes egasi "
    "tomonidan to'ldirilmagan. Ularni o'zingizdan to'qimang; agar savol "
    "shunday joyga tegishli bo'lsa, aniq javob bermang va biznes egasi "
    "bilan bog'lanishni tavsiya qiling.\n"
)


def build_system_prompt(type_key, bot_name, description):
    bot_type = get_type(type_key)
    text = bot_type["prompt"].format(
        name=bot_name,
        description=description
    )
    text += COMMON_RULES
    text += PLACEHOLDER_RULES
    if bot_type.get("notify"):
        text += OWNER_RULES
        text += LEAD_RULES
    return text


# ==========================================
# 3. MA'LUMOTLAR BAZASI
# ==========================================

def db_connect():
    return sqlite3.connect(DB_NAME, timeout=30)


def init_db():
    with db_connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS clients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                bot_name TEXT NOT NULL,
                description TEXT NOT NULL,
                token_enc TEXT NOT NULL UNIQUE,
                api_mode TEXT NOT NULL,
                api_key_enc TEXT
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_messages_chat
            ON messages (client_id, chat_id, id)
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS owners (
                owner_id INTEGER PRIMARY KEY,
                plan TEXT NOT NULL DEFAULT 'trial',
                trial_ends_at TEXT,
                expires_at TEXT,
                period_start TEXT,
                msg_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                months INTEGER NOT NULL DEFAULT 1,
                plan TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                note TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                confirmed_at TEXT
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_payments_status
            ON payments (status, id)
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS knowledge (
                client_id INTEGER PRIMARY KEY,
                content TEXT NOT NULL,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                name TEXT,
                phone TEXT,
                details TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_leads_owner
            ON leads (owner_id, id)
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                question TEXT NOT NULL,
                answer TEXT,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_questions_owner
            ON questions (owner_id, status, id)
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS stats (
                owner_id INTEGER NOT NULL,
                client_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                messages INTEGER NOT NULL DEFAULT 0,
                leads INTEGER NOT NULL DEFAULT 0,
                unresolved INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (owner_id, client_id, day)
            )
        """)
        columns = [
            row[1] for row in db.execute("PRAGMA table_info(clients)")
        ]
        if "bot_type" not in columns:
            db.execute(
                "ALTER TABLE clients "
                "ADD COLUMN bot_type TEXT DEFAULT 'custom'"
            )
        if "active" not in columns:
            db.execute(
                "ALTER TABLE clients "
                "ADD COLUMN active INTEGER NOT NULL DEFAULT 1"
            )
        db.commit()


def encrypt(value):
    return cipher.encrypt(value.encode()).decode()


def decrypt(value):
    return cipher.decrypt(value.encode()).decode()


def save_client(data):
    with db_connect() as db:
        cursor = db.execute("""
            INSERT INTO clients (
                owner_id, bot_name, description,
                token_enc, api_mode, api_key_enc, bot_type
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            data["owner_id"],
            data["bot_name"],
            data["description"],
            encrypt(data["token"]),
            data["api_mode"],
            encrypt(data["api_key"]) if data.get("api_key") else None,
            data.get("bot_type", DEFAULT_TYPE)
        ))
        db.commit()
        return cursor.lastrowid


def get_clients():
    with db_connect() as db:
        return db.execute("SELECT * FROM clients").fetchall()


def get_user_clients(owner_id):
    with db_connect() as db:
        return db.execute(
            "SELECT id, bot_name, bot_type, active FROM clients "
            "WHERE owner_id = ? ORDER BY id",
            (owner_id,)
        ).fetchall()


def get_client_row(client_id):
    with db_connect() as db:
        return db.execute(
            "SELECT * FROM clients WHERE id = ?", (client_id,)
        ).fetchone()


KNOWLEDGE_STORE_LIMIT = 40000
KNOWLEDGE_PROMPT_LIMIT = 9000


def get_knowledge(client_id):
    with db_connect() as db:
        row = db.execute(
            "SELECT content FROM knowledge WHERE client_id = ?", (client_id,)
        ).fetchone()
    return row[0] if row and row[0] else ""


def set_knowledge(client_id, content):
    content = (content or "").strip()[:KNOWLEDGE_STORE_LIMIT]
    with db_connect() as db:
        if content:
            db.execute(
                "INSERT OR REPLACE INTO knowledge (client_id, content) "
                "VALUES (?, ?)",
                (client_id, content)
            )
        else:
            db.execute(
                "DELETE FROM knowledge WHERE client_id = ?", (client_id,)
            )
        db.commit()


def append_knowledge(client_id, content):
    content = (content or "").strip()
    if not content:
        return get_knowledge(client_id)
    current = get_knowledge(client_id)
    merged = (current + "\n\n" + content).strip()
    set_knowledge(client_id, merged[-KNOWLEDGE_STORE_LIMIT:])
    return get_knowledge(client_id)


def knowledge_excerpt(question, content, limit=KNOWLEDGE_PROMPT_LIMIT):
    """Savolga eng yaqin parchalarni tanlaydi (kalit so'z bo'yicha)."""
    content = (content or "").strip()
    if len(content) <= limit:
        return content
    paragraphs = [
        part.strip()
        for part in re.split(r"\n\s*\n|\n", content)
        if part.strip()
    ]
    words = set(re.findall(r"\w{3,}", question.lower()))
    scored = []
    for index, paragraph in enumerate(paragraphs):
        tokens = set(re.findall(r"\w{3,}", paragraph.lower()))
        score = len(words & tokens)
        scored.append((score, index, paragraph))
    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen = []
    total = 0
    for _score, index, paragraph in scored:
        if total + len(paragraph) > limit:
            continue
        chosen.append((index, paragraph))
        total += len(paragraph) + 1
        if total >= limit * 0.9:
            break
    chosen.sort()
    return "\n\n".join(paragraph for _index, paragraph in chosen)


def set_client_active(client_id, active):
    with db_connect() as db:
        db.execute(
            "UPDATE clients SET active = ? WHERE id = ?",
            (1 if active else 0, client_id)
        )
        db.commit()


def rename_client(client_id, bot_name):
    with db_connect() as db:
        db.execute(
            "UPDATE clients SET bot_name = ? WHERE id = ?",
            (bot_name[:60], client_id)
        )
        db.commit()


def delete_client(client_id):
    with db_connect() as db:
        db.execute("DELETE FROM messages WHERE client_id = ?", (client_id,))
        db.execute("DELETE FROM clients WHERE id = ?", (client_id,))
        db.commit()


def today_tashkent():
    return datetime.now(TASHKENT_TZ).strftime("%Y-%m-%d")


def save_lead(client_id, owner_id, chat_id, name, phone, details):
    name = (name or "").strip()[:120]
    phone = (phone or "").strip()[:40]
    details = (details or "").strip()[:1500]
    with db_session() as db:
        cursor = db.execute(
            "INSERT INTO leads "
            "(client_id, owner_id, chat_id, name, phone, details) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (client_id, owner_id, chat_id, name, phone, details)
        )
        return cursor.lastrowid


def get_recent_leads(owner_id, limit=10):
    with db_connect() as db:
        return db.execute(
            "SELECT l.name, l.phone, l.details, l.created_at, c.bot_name "
            "FROM leads l LEFT JOIN clients c ON c.id = l.client_id "
            "WHERE l.owner_id = ? ORDER BY l.id DESC LIMIT ?",
            (owner_id, limit)
        ).fetchall()


def count_leads(owner_id):
    with db_connect() as db:
        row = db.execute(
            "SELECT COUNT(*) FROM leads WHERE owner_id = ?", (owner_id,)
        ).fetchone()
    return row[0] if row else 0


def bump_stat(owner_id, client_id, field):
    """Kunlik statistikani oshiradi: messages / leads / unresolved."""
    if field not in ("messages", "leads", "unresolved"):
        return
    day = today_tashkent()
    try:
        with db_session() as db:
            db.execute(
                "INSERT OR IGNORE INTO stats "
                "(owner_id, client_id, day, messages, leads, unresolved) "
                "VALUES (?, ?, ?, 0, 0, 0)",
                (owner_id, client_id, day)
            )
            db.execute(
                f"UPDATE stats SET {field} = {field} + 1 "
                "WHERE owner_id = ? AND client_id = ? AND day = ?",
                (owner_id, client_id, day)
            )
    except Exception as error:
        print("Statistika xatosi:", client_id, error)


def get_client_day_stats(client_id, day):
    with db_connect() as db:
        row = db.execute(
            "SELECT messages, leads, unresolved FROM stats "
            "WHERE client_id = ? AND day = ?",
            (client_id, day)
        ).fetchone()
    return row if row else (0, 0, 0)


def get_day_stats(owner_id, day):
    with db_connect() as db:
        return db.execute(
            "SELECT s.client_id, s.messages, s.leads, s.unresolved, "
            "c.bot_name FROM stats s "
            "LEFT JOIN clients c ON c.id = s.client_id "
            "WHERE s.owner_id = ? AND s.day = ? ORDER BY s.client_id",
            (owner_id, day)
        ).fetchall()


def save_unknown_question(client_id, owner_id, chat_id, question):
    """Bot javob bera olmagan savolni egasiga ko'rsatish uchun saqlaydi."""
    text = (question or "").strip()[:1500]
    if len(text) < 5:
        return
    try:
        with db_session() as db:
            row = db.execute(
                "SELECT id FROM questions WHERE client_id = ? "
                "AND question = ? "
                "AND created_at >= datetime('now', '-30 day')",
                (client_id, text)
            ).fetchone()
            if row:
                return
            db.execute(
                "INSERT INTO questions "
                "(client_id, owner_id, chat_id, question) "
                "VALUES (?, ?, ?, ?)",
                (client_id, owner_id, chat_id, text)
            )
    except Exception as error:
        print("Savolni saqlashda xatolik:", client_id, error)


def get_question(question_id):
    with db_connect() as db:
        return db.execute(
            "SELECT * FROM questions WHERE id = ?", (question_id,)
        ).fetchone()


def get_open_questions(owner_id, limit=10):
    with db_connect() as db:
        return db.execute(
            "SELECT q.id, q.question, q.created_at, c.bot_name "
            "FROM questions q LEFT JOIN clients c ON c.id = q.client_id "
            "WHERE q.owner_id = ? AND q.status = 'open' "
            "ORDER BY q.id DESC LIMIT ?",
            (owner_id, limit)
        ).fetchall()


def count_open_questions(owner_id):
    with db_connect() as db:
        row = db.execute(
            "SELECT COUNT(*) FROM questions "
            "WHERE owner_id = ? AND status = 'open'",
            (owner_id,)
        ).fetchone()
    return row[0] if row else 0


def mark_question_answered(question_id, answer):
    with db_session() as db:
        db.execute(
            "UPDATE questions SET answer = ?, status = 'answered' "
            "WHERE id = ?",
            ((answer or "")[:2000], question_id)
        )


def meta_get(key):
    with db_connect() as db:
        row = db.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
    return row[0] if row else None


def meta_set(key, value):
    with db_session() as db:
        db.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            (key, value)
        )


@contextmanager
def db_session():
    db = db_connect()
    try:
        yield db
        db.commit()
    finally:
        db.close()


# ==========================================
# 3.1. TARIFLAR VA LIMITLAR
# ==========================================

def utcnow():
    return datetime.now(timezone.utc)


def to_iso(moment):
    return moment.isoformat()


def parse_iso(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


OWNER_FIELDS = (
    "SELECT owner_id, plan, trial_ends_at, expires_at, "
    "period_start, msg_count FROM owners WHERE owner_id = ?"
)


def get_owner(owner_id):
    """Egasini qaytaradi; yo'q bo'lsa sinov rejimida yaratadi."""
    with db_session() as db:
        row = db.execute(OWNER_FIELDS, (owner_id,)).fetchone()
        if row:
            return row
        now = utcnow()
        trial_ends = to_iso(now + timedelta(days=TRIAL_DAYS))
        db.execute(
            "INSERT OR IGNORE INTO owners "
            "(owner_id, plan, trial_ends_at, period_start) "
            "VALUES (?, 'trial', ?, ?)",
            (owner_id, trial_ends, to_iso(now))
        )
        return db.execute(OWNER_FIELDS, (owner_id,)).fetchone()


def plan_info(owner_id):
    """Tarif holati: faol yoki yo'q, qachongacha, qancha limit."""
    owner_id, plan_key, trial_ends, expires_at, period_start, msg_count = (
        get_owner(owner_id)
    )
    plan = PLANS.get(PLAN_ALIASES.get(plan_key, plan_key), PLANS["trial"])
    now = utcnow()
    if plan_key == "trial":
        until = parse_iso(trial_ends)
        active = until is None or now < until
    elif plan_key == "custom":
        until = parse_iso(expires_at)
        active = until is None or now < until
    else:
        until = parse_iso(expires_at)
        active = until is not None and now < until
    return {
        "key": plan_key,
        "title": plan["title"],
        "bots": plan["bots"],
        "messages": plan["messages"],
        "is_trial": plan["trial"],
        "active": active,
        "until": until,
        "msg_count": msg_count,
        "period_start": parse_iso(period_start),
    }


def can_create_bot(owner_id):
    """Yangi bot yaratish mumkinmi — (yes/no, sabab)."""
    if owner_id in ADMIN_IDS:
        # Platforma egasi va jamoasi limitga tushmaydi.
        return True, ""
    info = plan_info(owner_id)
    if not info["active"]:
        return False, (
            "Tarif muddati tugagan.\n"
            "Tarifni faollashtirish uchun /tarif yuboring."
        )
    used = len(get_user_clients(owner_id))
    if used >= info["bots"]:
        return False, (
            f"«{info['title']}» tarifida {info['bots']} ta bot mumkin, "
            f"hozir {used} ta bor.\n"
            "Ko'proq bot uchun tarifni oshiring: /tarif"
        )
    return True, ""


def consume_message(owner_id):
    """Bitta javob uchun limitdan hisoblaydi."""
    info = plan_info(owner_id)
    if not info["active"]:
        return {"ok": False, "reason": "expired", "info": info}
    now = utcnow()
    period_start = info["period_start"]
    if period_start is None or now - period_start >= timedelta(
        days=PERIOD_DAYS
    ):
        with db_session() as db:
            db.execute(
                "UPDATE owners SET msg_count = 0, period_start = ? "
                "WHERE owner_id = ?",
                (to_iso(now), owner_id)
            )
        used = 0
    else:
        used = info["msg_count"]
    limit = info["messages"]
    cap = limit if limit else SAFETY_MESSAGE_CAP
    if used >= cap:
        reason = "limit" if limit else "safety"
        return {"ok": False, "reason": reason, "info": info}
    with db_session() as db:
        db.execute(
            "UPDATE owners SET msg_count = msg_count + 1 "
            "WHERE owner_id = ?",
            (owner_id,)
        )
    left = cap - used - 1
    return {"ok": True, "left": left, "info": info}


def activate_plan(owner_id, plan_key, months=1, amount=None, note=None):
    """Tarifni yoqadi — qo'lda tasdiq, keyinchalik Click/Payme ham shu yerga."""
    plan_key = PLAN_ALIASES.get(plan_key, plan_key)
    if plan_key not in PLANS:
        raise ValueError(f"Noma'lum tarif: {plan_key}")
    now = utcnow()
    info = plan_info(owner_id)
    if info["active"] and info["until"] and info["until"] > now:
        start = info["until"]
    else:
        start = now
    until = start + timedelta(days=30 * max(1, months))
    with db_session() as db:
        db.execute(
            "UPDATE owners SET plan = ?, expires_at = ?, msg_count = 0, "
            "period_start = ? WHERE owner_id = ?",
            (plan_key, to_iso(until), to_iso(now), owner_id)
        )
        db.execute(
            "INSERT INTO payments (owner_id, amount, months, plan, status, "
            "note, confirmed_at) VALUES (?, ?, ?, ?, 'confirmed', ?, ?)",
            (owner_id, amount or 0, months, plan_key, note, to_iso(now))
        )
    return until


def plan_status_text(owner_id):
    info = plan_info(owner_id)
    if info["until"]:
        until_text = info["until"].strftime("%d.%m.%Y")
    else:
        until_text = "—"
    state = "🟢 Faol" if info["active"] else "⏸️ To'xtatilgan"
    if info["messages"]:
        messages_text = (
            f"{info['msg_count']}/{info['messages']} "
            f"(qoldi: {max(0, info['messages'] - info['msg_count'])})"
        )
    else:
        messages_text = f"{info['msg_count']} (cheklanmagan)"
    bots_limit = "∞" if owner_id in ADMIN_IDS else info["bots"]
    return (
        f"Tarif: {info['title']} ({state})\n"
        f"Amal qiladi: {until_text} gacha\n"
        f"Botlar: {len(get_user_clients(owner_id))}/{bots_limit}\n"
        f"Shu oyda xabarlar: {messages_text}"
    )


def save_message(client_id, chat_id, role, content):
    try:
        with db_session() as db:
            db.execute(
                "INSERT INTO messages (client_id, chat_id, role, content) "
                "VALUES (?, ?, ?, ?)",
                (client_id, chat_id, role, encrypt(content))
            )
            db.execute("""
                DELETE FROM messages
                WHERE client_id = ? AND chat_id = ?
                AND id NOT IN (
                    SELECT id FROM messages
                    WHERE client_id = ? AND chat_id = ?
                    ORDER BY id DESC LIMIT ?
                )
            """, (client_id, chat_id, client_id, chat_id, HISTORY_KEEP))
    except Exception as error:
        print("Xabarni saqlashda xatolik:", client_id, error)


def load_history(client_id, chat_id):
    history = []
    try:
        with db_session() as db:
            rows = db.execute(
                "SELECT role, content FROM messages "
                "WHERE client_id = ? AND chat_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (client_id, chat_id, HISTORY_LIMIT)
            ).fetchall()
        for role, content in reversed(rows):
            try:
                history.append({"role": role, "content": decrypt(content)})
            except Exception:
                continue
    except Exception as error:
        print("Tarixni o'qishda xatolik:", client_id, error)
    return history


def clear_history(client_id, chat_id):
    try:
        with db_session() as db:
            db.execute(
                "DELETE FROM messages WHERE client_id = ? AND chat_id = ?",
                (client_id, chat_id)
            )
    except Exception as error:
        print("Tarixni tozalashda xatolik:", client_id, error)


# ==========================================
# 4. MIJOZ BOTINI ISHGA TUSHIRISH
# ==========================================

def text_to_speech(text, voice=None, rate=None):
    """Matnni o'zbek ovoziga o'giradi. Xato bo'lsa None qaytaradi."""
    if not TTS_ENABLED or not text:
        return None
    voice = voice if voice in TTS_VOICES else TTS_VOICE
    rate = rate if rate in TTS_RATES else "+0%"
    clean = re.sub(r"[*_`#>|]+", " ", text)
    clean = re.sub(r"\s+", " ", clean).strip()[:600]
    if not clean:
        return None
    try:
        import asyncio

        import edge_tts

        async def _synth():
            audio = bytearray()
            async for chunk in edge_tts.Communicate(
                clean, voice, rate=rate
            ).stream():
                if chunk["type"] == "audio":
                    audio.extend(chunk["data"])
            return bytes(audio)

        data = asyncio.run(_synth())
        return data or None
    except Exception as error:
        print("TTS xatosi:", error)
        return None


def audio_to_mp3(path):
    """Gemini faqat mp3/wav qabul qiladi — boshqa formatni o'giradi.

    (matn, vaqtinchalik fayl yoki None) qaytaradi.
    """
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext in ("mp3", "wav"):
        return path, None
    try:
        import subprocess

        import imageio_ffmpeg

        out = path + ".mp3"
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
                "-i", path, "-ac", "1", "-ar", "16000", "-b:a", "48k", out,
            ],
            check=True, timeout=60,
        )
        return out, out
    except Exception as error:
        print("Ovozni o'girish xatosi:", error)
        return None, None


def transcribe_with_audio(ai, path):
    """Gemini input_audio orqali ovozni matnga o'giradi."""
    with open(path, "rb") as handle:
        data = base64.b64encode(handle.read()).decode()
    response = ai.chat.completions.create(
        model=MODEL,
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": (
                        "Bu ovozli xabarni so'zma-so'z matnga o'gir. "
                        "Faqat matnni qaytar, izoh yozma."
                    ),
                },
                {
                    "type": "input_audio",
                    "input_audio": {
                        "data": data,
                        "format": os.path.splitext(path)[1].lower().lstrip("."),
                    },
                },
            ],
        }],
        max_tokens=600,
    )
    return (response.choices[0].message.content or "").strip()


def transcribe_voice(ai, path):
    """Ovozli xabarni matnga o'giradi.

    Tartib: STT_* provayder (bo'lsa) -> Gemini input_audio -> OpenAI.
    """
    if STT_BASE_URL and STT_API_KEY:
        try:
            stt = OpenAI(api_key=STT_API_KEY, base_url=STT_BASE_URL)
            with open(path, "rb") as handle:
                result = stt.audio.transcriptions.create(model=STT_MODEL, file=handle)
            text = (getattr(result, "text", "") or "").strip()
            if text:
                return text
        except Exception as error:
            print("STT xatosi:", error)
    target, temporary = audio_to_mp3(path)
    try:
        if target:
            text = transcribe_with_audio(ai, target)
            if text:
                return text
    except Exception as error:
        print("Ovoz->matn xatosi:", error)
    finally:
        if temporary and os.path.exists(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass
    with open(path, "rb") as handle:
        try:
            result = ai.audio.transcriptions.create(
                model="gpt-4o-mini-transcribe", file=handle
            )
            return (getattr(result, "text", "") or "").strip()
        except Exception as error:
            print("Transkripsiya zaxira xatosi:", error)
            return ""


def customer_bot_worker(data):
    client_id = data[0]
    try:
        owner_id = data[1]
        bot_name = data[2]
        description = data[3]
        token = decrypt(data[4])
        api_mode = data[5]
        type_key = data[7] if len(data) > 7 and data[7] else DEFAULT_TYPE
        bot_type = get_type(type_key)
        notify_enabled = bool(bot_type.get("notify"))

        if api_mode == "own":
            api_key = decrypt(data[6])
            # Mijozning shaxsiy kaliti — o'z provayderida ishlatiladi (odatda OpenAI).
            base_url = os.getenv("OWN_API_BASE_URL", "").strip() or None
        else:
            api_key = OPENAI_API_KEY
            base_url = BASE_URL or None

        if not api_key:
            print("API kalit topilmadi:", client_id)
            return

        customer_bot = telebot.TeleBot(token)
        with bots_lock:
            bot_instances[client_id] = customer_bot
        ai = OpenAI(api_key=api_key, base_url=base_url)
        system_message = {
            "role": "system",
            "content": build_system_prompt(type_key, bot_name, description)
        }

        recent = {}
        warned = {}
        recent_lock = threading.Lock()

        def check_rate(chat_id):
            now = time.time()
            with recent_lock:
                stamps = recent.setdefault(chat_id, deque())
                while stamps and now - stamps[0] > RATE_LIMIT_SECONDS:
                    stamps.popleft()
                if len(stamps) < RATE_LIMIT_COUNT:
                    stamps.append(now)
                    return "ok"
                last_warn = warned.get(chat_id, 0)
                if now - last_warn > RATE_LIMIT_SECONDS:
                    warned[chat_id] = now
                    return "warn"
                return "silent"

        def notify_owner(message, question, reply_text):
            try:
                user = message.from_user
                full_name = " ".join(
                    part for part in [user.first_name, user.last_name] if part
                ) or "Noma'lum"
                username = f"@{user.username}" if user.username else "yo'q"
                text = (
                    f"🔔 <b>{html.escape(bot_name)}</b> botida yangi so'rov\n\n"
                    f"👤 Mijoz: <a href=\"tg://user?id={user.id}\">"
                    f"{html.escape(full_name)}</a>\n"
                    f"🔗 Username: {html.escape(username)}\n\n"
                    f"💬 Xabar: {html.escape(question[:700])}\n\n"
                    f"🤖 Bot javobi: {html.escape(reply_text[:500])}"
                )
                main_bot.send_message(owner_id, text, parse_mode="HTML")
            except Exception as error:
                print("Egasiga xabar yuborib bo'lmadi:", client_id, error)

        def notify_lead(message, name, phone, details):
            try:
                user = message.from_user
                full_name = " ".join(
                    part for part in [user.first_name, user.last_name] if part
                ) or "Noma'lum"
                username = f"@{user.username}" if user.username else "yo'q"
                stamp = datetime.now(TASHKENT_TZ).strftime("%d.%m.%Y %H:%M")
                text = (
                    f"🛒 <b>{html.escape(bot_name)}</b> — yangi buyurtma!\n\n"
                    f"👤 Ism: <b>{html.escape(name or full_name)}</b>\n"
                    f"📞 Telefon: <b>{html.escape(phone)}</b>\n"
                    f"📝 Tafsilot: {html.escape(details or '—')}\n\n"
                    f"💬 Mijoz: <a href=\"tg://user?id={user.id}\">"
                    f"{html.escape(full_name)}</a> "
                    f"({html.escape(username)})\n"
                    f"🕐 {stamp}"
                )
                main_bot.send_message(owner_id, text, parse_mode="HTML")
            except Exception as error:
                print("Buyurtma xabarini yuborib bo'lmadi:", client_id, error)

        billing_notice = {"at": 0.0}

        def notify_billing(reason, info):
            now = time.time()
            if now - billing_notice["at"] < 3600:
                return
            billing_notice["at"] = now
            if reason == "limit":
                text = (
                    f"⚠️ «{bot_name}» botida oylik xabar limiti tugadi "
                    f"({info['messages']} ta). Mijozlarga javob to'xtatildi.\n"
                    "Tarifni oshirish yoki yangilash: /tarif"
                )
            else:
                text = (
                    f"⚠️ «{bot_name}» botining tarif muddati tugagan, "
                    "bot mijozlarga javob bermayapti.\n"
                    "Yangilash uchun: /tarif"
                )
            try:
                main_bot.send_message(owner_id, text)
            except Exception as error:
                print("Limit xabarini yuborib bo'lmadi:", client_id, error)

        @customer_bot.message_handler(commands=["start"])
        def welcome(message):
            # Yaratish paytida bot o'zi salomlagan bo'lsa, ketma-ket /start
            # uchun ikkinchi marta salomlashmaymiz.
            key = f"greeted:{client_id}:{message.chat.id}"
            last = meta_get(key)
            if last:
                try:
                    if time.time() - int(last) < GREET_DEDUPE_SECONDS:
                        print("Start takroran:", bot_name, message.chat.id)
                        return
                except ValueError:
                    pass
            text = bot_type["welcome"].format(name=bot_name)
            info = plan_info(owner_id)
            if info["is_trial"]:
                text += "\n\n🧪 Sinov rejimi — ALTron AI"
            customer_bot.reply_to(
                message, text, reply_markup=welcome_keyboard(type_key)
            )
            meta_set(key, str(int(time.time())))

        @customer_bot.message_handler(commands=["reset"])
        def reset_history(message):
            clear_history(client_id, message.chat.id)
            customer_bot.reply_to(message, "Suhbat tarixi tozalandi.")

        def handle_question(message, question, as_voice=False):
            chat_id = message.chat.id
            question = (question or "").strip()
            if not question:
                return
            question = question[:MAX_QUESTION_LENGTH]
            rate = check_rate(chat_id)
            if rate == "warn":
                customer_bot.reply_to(
                    message,
                    "Juda tez yozyapsiz. Iltimos, biroz kutib qayta yozing."
                )
                return
            if rate == "silent":
                return
            usage = consume_message(owner_id)
            if not usage["ok"]:
                customer_bot.reply_to(
                    message,
                    "Bu bot hozircha javob bera olmaydi. "
                    "Iltimos, keyinroq yozing."
                )
                notify_billing(usage["reason"], usage["info"])
                return
            try:
                history = load_history(client_id, chat_id)
                history.append({"role": "user", "content": question})
                messages = [system_message]
                knowledge = knowledge_excerpt(
                    question, get_knowledge(client_id)
                )
                if knowledge:
                    messages.append({
                        "role": "system",
                        "content": (
                            "Biznes haqidagi ma'lumotlar. Javobni faqat shu "
                            "ma'lumotlarga va tavsifga asoslab ber. Ma'lumot "
                            "yo'q bo'lsa — taxmin qilma, mijozni biznes "
                            "egasiga bog'lanishga yo'naltir.\n\n" + knowledge
                        )
                    })
                request_messages = [*messages, *history]
                response = ai.chat.completions.create(
                    model=MODEL,
                    messages=request_messages,
                    max_tokens=bot_type["tokens"],
                    tools=[LEAD_TOOL],
                    tool_choice="auto"
                )
                reply = response.choices[0].message
                lead_saved = False

                if reply.tool_calls:
                    tool_results = []
                    for call in reply.tool_calls:
                        function_name = call.function.name
                        if function_name == "save_lead":
                            try:
                                args = json.loads(
                                    call.function.arguments or "{}"
                                )
                            except (ValueError, TypeError):
                                args = {}
                            lead_name = str(args.get("name") or "").strip()
                            lead_phone = str(args.get("phone") or "").strip()
                            lead_details = str(
                                args.get("details") or ""
                            ).strip()
                            if lead_phone and (lead_name or lead_details):
                                save_lead(
                                    client_id, owner_id, chat_id,
                                    lead_name, lead_phone, lead_details
                                )
                                bump_stat(owner_id, client_id, "leads")
                                notify_lead(
                                    message, lead_name, lead_phone,
                                    lead_details
                                )
                                lead_saved = True
                                content = "Buyurtma egasiga yuborildi."
                            else:
                                content = (
                                    "Ma'lumot to'liq emas: ism, telefon va "
                                    "tafsilotlarni so'rab oling."
                                )
                        else:
                            content = "Bunday funksiya mavjud emas."
                        tool_results.append({
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": content
                        })

                    assistant_call = {
                        "role": "assistant",
                        "content": reply.content or None,
                        "tool_calls": [
                            {
                                "id": call.id,
                                "type": "function",
                                "function": {
                                    "name": call.function.name,
                                    "arguments": call.function.arguments
                                }
                            }
                            for call in reply.tool_calls
                        ]
                    }
                    try:
                        followup = ai.chat.completions.create(
                            model=MODEL,
                            messages=[
                                *request_messages, assistant_call,
                                *tool_results
                            ],
                            max_tokens=bot_type["tokens"]
                        )
                        result = followup.choices[0].message.content or ""
                    except Exception as followup_error:
                        print("AI davom xatosi:", client_id, followup_error)
                        result = (
                            "Buyurtmangiz qabul qilindi. Tez orada siz bilan "
                            "bog'lanamiz."
                            if lead_saved else ""
                        )
                else:
                    result = reply.content or ""

                needs_owner = OWNER_MARKER in result
                result = result.replace(OWNER_MARKER, "").strip()
                if not result:
                    result = "Javob tayyorlashda xatolik yuz berdi."
                save_message(client_id, chat_id, "user", question)
                save_message(client_id, chat_id, "assistant", result)
                customer_bot.reply_to(message, result)
                if as_voice:
                    audio = text_to_speech(result)
                    if audio:
                        try:
                            customer_bot.send_voice(
                                chat_id, io.BytesIO(audio)
                            )
                        except Exception as voice_error:
                            print("Ovoz yuborilmadi:", client_id, voice_error)
                bump_stat(owner_id, client_id, "messages")
                if needs_owner and notify_enabled and not lead_saved:
                    bump_stat(owner_id, client_id, "unresolved")
                    save_unknown_question(
                        client_id, owner_id, chat_id, question
                    )
                    notify_owner(message, question, result)
            except Exception as error:
                print("AI xatolik:", client_id, error)
                customer_bot.reply_to(
                    message,
                    "Texnik xatolik yuz berdi. Keyinroq urinib ko'ring."
                )

        if type_key == "hisobchi" and accountant_module is not None:
            def accountant_ai(prompt):
                reply = ai.chat.completions.create(
                    model=MODEL,
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=400,
                )
                return reply.choices[0].message.content

            accountant_module.register(
                customer_bot,
                client_id=client_id,
                db_path=ACCOUNTANT_DB,
                ai_call=accountant_ai,
            )

        @customer_bot.message_handler(content_types=["text"])
        def answer(message):
            question = (message.text or "").strip()
            if not question:
                return
            print("Xabar:", bot_name, message.chat.id, question[:80])
            handle_question(message, question)

        @customer_bot.message_handler(content_types=["voice"])
        def voice_answer(message):
            chat_id = message.chat.id
            duration = getattr(message.voice, "duration", 0) or 0
            if duration > 120:
                customer_bot.reply_to(
                    message,
                    "Ovozli xabar juda uzun. Iltimos, qisqaroq qilib "
                    "yuboring yoki yozib yozing."
                )
                return
            tmp_path = None
            try:
                file_info = customer_bot.get_file(message.voice.file_id)
                suffix = os.path.splitext(file_info.file_path)[1] or ".oga"
                tmp_path = os.path.join(
                    tempfile.gettempdir(),
                    f"voice_{client_id}_{chat_id}_{int(time.time())}{suffix}"
                )
                with open(tmp_path, "wb") as handle:
                    try:
                        # pyTelegramBotAPI >= 4.x: baytlarni qaytaradi
                        handle.write(customer_bot.download_file(file_info.file_path))
                    except TypeError:
                        # eski versiya: fayl obyektiga yozadi
                        customer_bot.download_file(file_info.file_path, handle)
                text = transcribe_voice(ai, tmp_path)
            except Exception as error:
                print("Ovozli xabar xatosi:", client_id, error)
                customer_bot.reply_to(
                    message,
                    "Ovozli xabarni eshitib bo'lmadi. Iltimos, yozib "
                    "yuboring."
                )
                return
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
            if not text:
                customer_bot.reply_to(
                    message,
                    "Ovozli xabarni tushunolmadim. Iltimos, yozib yuboring."
                )
                return
            print("Ovoz:", bot_name, chat_id, text[:80])
            handle_question(message, text, as_voice=True)

        try:
            customer_bot.get_me()
        except Exception as error:
            text = str(error).lower()
            if "unauthorized" in text or "401" in text:
                print(
                    "Mijoz boti o'chirildi (token yaroqsiz):",
                    client_id, bot_name,
                )
                set_client_active(client_id, 0)
                try:
                    main_bot.send_message(
                        owner_id,
                        f"⚠️ «{bot_name}» boti to'xtatildi: token yaroqsiz "
                        "(bot o'chirilgan yoki token yangilangan).\n\n"
                        "Qayta ulash uchun: /mybots",
                    )
                except Exception:
                    pass
                return
            print("Mijoz boti tekshiruvi xatosi:", client_id, error)

        print("Mijoz boti ishga tushdi:", bot_name, f"({type_key})")
        customer_bot.infinity_polling(
            skip_pending=False, timeout=30, long_polling_timeout=30
        )
    except Exception as error:
        print("Bot ishga tushirish xatosi:", client_id, error)
    finally:
        with bots_lock:
            running_bots.discard(client_id)
            bot_instances.pop(client_id, None)


def stop_customer_bot(client_id):
    with bots_lock:
        customer_bot = bot_instances.get(client_id)
    if not customer_bot:
        return
    try:
        customer_bot.stop_polling()
        print("Mijoz boti to'xtatildi:", client_id)
    except Exception as error:
        print("Botni to'xtatishda xatolik:", client_id, error)


def restart_customer_bot(client_id):
    stop_customer_bot(client_id)
    time.sleep(3)
    client = get_client_row(client_id)
    if client and client[8]:
        start_customer_bot(client)


def start_customer_bot(data):
    client_id = data[0]
    with bots_lock:
        if client_id in running_bots:
            return
        running_bots.add(client_id)
    thread = threading.Thread(
        target=customer_bot_worker, args=(data,), daemon=True
    )
    thread.start()


def restore_bots():
    clients = get_clients()
    print("Tiklanadigan mijoz botlari:", len(clients))
    for client in clients:
        if len(client) > 8 and client[8] == 0:
            print("  o'tkazildi (to'xtatilgan):", client[0], client[1])
            continue
        print("  tiklanadi:", client[0], client[1])
        start_customer_bot(client)


# ==========================================
# 4.1. MIJOZ BOTIGA ALTRON LOGOSI VA TAVSIFI
# ==========================================

LOGO_VERSION = "2"


def apply_logo_to_existing():
    """Mavjud mijoz botlariga logotipni bir marta o'rnatadi."""
    for client in get_clients():
        key = f"logo:{client[0]}"
        with db_connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if row and row[0] == LOGO_VERSION:
            continue
        try:
            token = decrypt(client[4])
        except Exception as error:
            print("Logo: token ochilmadi", client[0], error)
            continue
        if set_default_logo(token):
            with db_connect() as db:
                db.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    (key, LOGO_VERSION)
                )
                db.commit()
            print("Logo qo'yildi:", client[0], client[2])
        else:
            print("Logo qo'yilmadi:", client[0], client[2])
        time.sleep(1.5)


def normalize_logo_bytes(path, size=640):
    """Logotipni Telegram talab qilgan kvadrat 640x640 ga keltiradi."""
    try:
        from io import BytesIO
        from PIL import Image

        with Image.open(path) as image:
            image = image.convert("RGB")
            width, height = image.size
            side = min(width, height)
            left = (width - side) // 2
            top = (height - side) // 2
            image = image.crop((left, top, left + side, top + side))
            if image.size != (size, size):
                image = image.resize((size, size), Image.LANCZOS)
            buffer = BytesIO()
            image.save(buffer, "JPEG", quality=92)
            return buffer.getvalue()
    except Exception as error:
        print("Logo tayyorlashda xatolik:", error)
        with open(path, "rb") as logo_file:
            return logo_file.read()


def set_default_logo(token):
    """
    Har bir yangi mijoz botiga Altron logotipi va mualliflik tavsifini
    o'rnatadi. logo.jpg fayli bot_v5.py bilan bir papkada bo'lishi kerak.
    """
    logo_ok = False

    if os.path.exists(LOGO_PATH):
        try:
            logo_bytes = normalize_logo_bytes(LOGO_PATH)
            response = requests.post(
                f"https://api.telegram.org/bot{token}/setMyProfilePhoto",
                data={
                    "photo": json.dumps({
                        "type": "static",
                        "photo": "attach://logo"
                    })
                },
                files={"logo": ("logo.jpg", logo_bytes, "image/jpeg")},
                timeout=30
            )
            result = response.json()
            logo_ok = bool(result.get("ok"))
            if not logo_ok:
                print("Logo qo'yilmadi:", result.get("description"))
        except Exception as error:
            print("Logo qo'yishda xatolik:", error)
    else:
        print("logo.jpg topilmadi. Fayl bot_v5.py bilan bir papkada bo'lishi kerak.")

    try:
        attribution = (
            "</> @Altron_Abdulhadiy_bot tomonidan yaratilgan va boshqariladi"
        )
        # Profil sahifasidagi "About" qatori
        short_response = requests.post(
            f"https://api.telegram.org/bot{token}/setMyShortDescription",
            data={"short_description": attribution},
            timeout=30
        )
        short_result = short_response.json()
        if not short_result.get("ok"):
            print("Qisqa tavsif o'rnatilmadi:", short_result.get("description"))

        # Botning to'liq tavsifi
        response = requests.post(
            f"https://api.telegram.org/bot{token}/setMyDescription",
            data={"description": attribution},
            timeout=30
        )
        result = response.json()
        if not result.get("ok"):
            print("Bot tavsifi o'rnatilmadi:", result.get("description"))
    except Exception as error:
        print("Bot tavsifini o'rnatishda xatolik:", error)

    return logo_ok


# ==========================================
# 5. YORDAMCHI FUNKSIYALAR
# ==========================================

def setup_menu_commands():
    try:
        main_bot.set_my_commands([
            types.BotCommand("start", "Bosh menyu"),
            types.BotCommand("newbot", "Yangi bot yaratish"),
            types.BotCommand("mybots", "Botlarim"),
            types.BotCommand("buyurtmalar", "Buyurtmalar"),
            types.BotCommand("savollar", "Javobsiz savollar"),
            types.BotCommand("tarif", "Tarif va to'lov"),
            types.BotCommand("help", "Yordam"),
        ])
    except Exception as error:
        print("Menyu o'rnatishda xatolik:", error)


MENU_CALLBACK = "menu:main"
CANCEL_CALLBACK = "flow:cancel"


def screen_keyboard(back_callback=None):
    """Ichki ekranlar uchun pastki qator: orqaga + bosh menyu."""
    keyboard = types.InlineKeyboardMarkup()
    row = []
    if back_callback:
        row.append(types.InlineKeyboardButton(
            "⬅️ Orqaga", callback_data=back_callback
        ))
    row.append(types.InlineKeyboardButton(
        "🏠 Bosh menyu", callback_data=MENU_CALLBACK
    ))
    keyboard.row(*row)
    return keyboard


def add_cancel_row(keyboard):
    """Yaratish jarayonidagi har bir ekranga «Bekor qilish» qo'shadi."""
    keyboard.row(types.InlineKeyboardButton(
        "❌ Bekor qilish", callback_data=CANCEL_CALLBACK
    ))
    return keyboard


def main_keyboard():
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton(
        "🚀 Bot yaratish — bepul sinov", callback_data="create_bot"
    ))
    keyboard.row(
        types.InlineKeyboardButton("📋 Botlarim", callback_data="my_bots"),
        types.InlineKeyboardButton(
            "📊 Panel",
            web_app=types.WebAppInfo(url=f"{WEBAPP_BASE}/app")
        ),
    )
    keyboard.row(
        types.InlineKeyboardButton("🛒 Buyurtmalar", callback_data="show_leads"),
        types.InlineKeyboardButton("❓ Savollar", callback_data="show_questions"),
    )
    keyboard.add(types.InlineKeyboardButton(
        "💳 Tarif va to'lov", callback_data="show_tarif"
    ))
    keyboard.add(types.InlineKeyboardButton(
        "ℹ️ Yordam", callback_data="show_help"
    ))
    return keyboard


def type_keyboard():
    keyboard = types.InlineKeyboardMarkup()
    for key, item in BOT_TYPES.items():
        keyboard.add(types.InlineKeyboardButton(
            item.get("button") or item["title"], callback_data=f"type_{key}"
        ))
    return add_cancel_row(keyboard)


def template_keyboard():
    keyboard = types.InlineKeyboardMarkup()
    for key, item in TEMPLATES.items():
        keyboard.add(types.InlineKeyboardButton(
            item["title"], callback_data=f"tpl_{key}"
        ))
    keyboard.add(types.InlineKeyboardButton(
        "✍️ O'zim yozaman", callback_data="tpl_empty"
    ))
    return add_cancel_row(keyboard)


def creation_total(type_key):
    """Yaratish qadamlarining umumiy soni — turga qarab."""
    info = get_type(type_key or DEFAULT_TYPE)
    return 2 if info.get("skip_description") else 3


WIZARD_FIELDS = ("address", "contact", "hours", "services")

WIZARD_PROMPTS = {
    "address": (
        "📍 **Manzil** — mijozlar sizni qayerda topadi?\n"
        "Masalan: «Chilonzor, 12-mavze» yoki «Onlayn»."
    ),
    "contact": (
        "📞 **Aloqa** — telefon raqam yoki @username?\n"
        "Masalan: «+998 90 123 45 67» yoki «@baraka_market»."
    ),
    "hours": (
        "🕐 **Ish vaqti** — qaysi kunlari va soat nechida?\n"
        "Masalan: «Dush–Shan, 9:00–19:00»."
    ),
}

WIZARD_CHOICES = {
    "online": "Onlayn (manzilsiz)",
    "hours9": "har kuni 9:00–19:00",
}


def wizard_keyboard(field):
    keyboard = types.InlineKeyboardMarkup()
    if field == "address":
        keyboard.add(types.InlineKeyboardButton(
            "🌐 Onlayn", callback_data=f"wo:{field}:online"
        ))
    elif field == "hours":
        keyboard.add(types.InlineKeyboardButton(
            "🕐 Har kuni 9:00–19:00", callback_data=f"wo:{field}:hours9"
        ))
    keyboard.add(types.InlineKeyboardButton(
        "⏭ O'tkazib yuborish", callback_data=f"wo:{field}:skip"
    ))
    return add_cancel_row(keyboard)


def ask_wizard_field(chat_id, state, field, first=False):
    state["step"] = f"wizard_{field}"
    total = creation_total(state.get("bot_type"))
    index = WIZARD_FIELDS.index(field) + 1
    head = (
        f"📝 **2/{total} · Savol {index}/{len(WIZARD_FIELDS)}**\n\n"
    )
    if first:
        head += (
            "Biznesingiz haqida 4 ta qisqa savol. Har biriga bir qatordan "
            "javob yozing yoki tayyor tugmani bosing.\n\n"
        )
    if field == "services":
        question = state.get("services_question") or (
            "🧾 **Xizmatlar va narxlar** — nimalar taklif qilasiz?"
        )
    else:
        question = WIZARD_PROMPTS[field]
    main_bot.send_message(
        chat_id, head + question, reply_markup=wizard_keyboard(field)
    )


def compose_knowledge(state):
    """Ustad javoblaridan bilim bazasi matnini tuzadi."""
    item = TEMPLATES.get(state.get("template_key")) or {}
    lines = [f"Nomi: {state.get('bot_name') or 'Mening botim'}"]
    if item.get("about"):
        lines.append(f"Faoliyat: {item['about']}")
    if state.get("address"):
        lines.append(f"Manzil: {state['address']}")
    if state.get("hours"):
        lines.append(f"Ish vaqti: {state['hours']}")
    if state.get("contact"):
        lines.append(f"Aloqa: {state['contact']}")
    if state.get("services"):
        lines.append(f"Xizmatlar va narxlar: {state['services']}")
    return "\n".join(lines)


def finish_wizard(chat_id, state):
    text = compose_knowledge(state)
    state["description"] = text
    state["step"] = "description_confirm"
    keyboard = types.InlineKeyboardMarkup()
    keyboard.row(
        types.InlineKeyboardButton("✅ Boshlash", callback_data="desc_ok"),
        types.InlineKeyboardButton("✏️ Tahrirlash", callback_data="desc_edit"),
    )
    main_bot.send_message(
        chat_id,
        "📄 **Bilim bazasi tayyor**\n\n" + md_escape(text) + "\n\n"
        "Shu ma'lumot asosida bot mijozlarga javob beradi. "
        "Xato bo'lsa — «✏️ Tahrirlash».",
        reply_markup=keyboard
    )


def wizard_advance(chat_id, state, field, value):
    if value:
        state[field] = value.strip()[:300]
    index = WIZARD_FIELDS.index(field)
    if index + 1 < len(WIZARD_FIELDS):
        ask_wizard_field(chat_id, state, WIZARD_FIELDS[index + 1])
    else:
        finish_wizard(chat_id, state)


def begin_creation(chat_id, user_id):
    allowed, reason = can_create_bot(user_id)
    if not allowed:
        main_bot.send_message(chat_id, reason)
        return
    user_states[user_id] = {"step": "type", "owner_id": user_id}
    main_bot.send_message(
        chat_id,
        "🚀 **Bot turi**\n\n"
        "Qaysi bot kerak? Tugmani tanlang — keyin nom so'rayman va "
        "biznesingiz haqida bir nechta qisqa savol beraman.",
        reply_markup=type_keyboard()
    )


def bots_keyboard(user_id):
    keyboard = types.InlineKeyboardMarkup()
    for client in get_user_clients(user_id):
        icon = "▶️" if client[3] else "⏸️"
        keyboard.add(types.InlineKeyboardButton(
            f"{icon} {client[1]}", callback_data=f"bm:{client[0]}"
        ))
    keyboard.add(types.InlineKeyboardButton(
        "➕ Yangi bot", callback_data="create_bot"
    ))
    keyboard.row(types.InlineKeyboardButton(
        "🏠 Bosh menyu", callback_data=MENU_CALLBACK
    ))
    return keyboard


def show_my_bots(chat_id, user_id):
    clients = get_user_clients(user_id)
    if not clients:
        main_bot.send_message(
            chat_id,
            "Hozircha botingiz yo'q.\n\n"
            "Birinchisini 5 daqiqada yaratamiz — pastdagi "
            "«🚀 Bot yaratish» tugmasini bosing.",
            reply_markup=main_keyboard()
        )
        return
    main_bot.send_message(
        chat_id,
        "📋 **Mening botlarim**\n\n"
        "Boshqarish uchun botni tanlang: nomini o'zgartirish, "
        "to'xtatish yoki o'chirish mumkin.",
        reply_markup=bots_keyboard(user_id)
    )


def bot_card_text(client):
    type_title = get_type(client[7] or DEFAULT_TYPE)["title"]
    status = "🟢 Faol" if client[8] else "⏸️ To'xtatilgan"
    messages, leads, unresolved = get_client_day_stats(
        client[0], today_tashkent()
    )
    if messages or leads or unresolved:
        stats_line = (
            f"📊 Bugun: {messages} xabar · {leads} buyurtma · "
            f"{unresolved} javobsiz savol"
        )
    else:
        stats_line = "📊 Bugun: hali xabar yo'q"
    return (
        f"⚙️ **{md_escape(client[2])}**\n\n"
        f"Tur: {type_title}\n"
        f"Holat: {status}\n"
        f"{stats_line}\n\n"
        "Nom o'zgarsa, bot o'zini shu nom bilan tanishtiradi. "
        "Telegram'dagi username o'zgarmaydi."
    )


def bot_card_keyboard(client):
    client_id = client[0]
    keyboard = types.InlineKeyboardMarkup()
    if client[8]:
        toggle_label, toggle_data = "⏸️ To'xtatish", f"bm_off:{client_id}"
    else:
        toggle_label, toggle_data = "▶️ Yoqish", f"bm_on:{client_id}"
    keyboard.row(
        types.InlineKeyboardButton(toggle_label, callback_data=toggle_data),
        types.InlineKeyboardButton(
            "✏️ Nomi", callback_data=f"bm_name:{client_id}"
        ),
    )
    keyboard.add(types.InlineKeyboardButton(
        "📚 Bilim bazasi", callback_data=f"bm_kb:{client_id}"
    ))
    keyboard.add(types.InlineKeyboardButton(
        "🗑️ O'chirish", callback_data=f"bm_del:{client_id}"
    ))
    keyboard.add(types.InlineKeyboardButton(
        "⬅️ Orqaga", callback_data="my_bots"
    ))
    return keyboard


def show_bot_card(chat_id, user_id, client_id, message_id=None):
    client = get_client_row(client_id)
    if not client or client[1] != user_id:
        main_bot.send_message(chat_id, "Bot topilmadi.")
        return
    text = bot_card_text(client)
    markup = bot_card_keyboard(client)
    if message_id:
        try:
            main_bot.edit_message_text(
                text, chat_id, message_id, reply_markup=markup
            )
            return
        except Exception as error:
            print("Kartani yangilashda xatolik:", error)
    main_bot.send_message(chat_id, text, reply_markup=markup)


# ==========================================
# 6. ASOSIY ALTRON BOTI
# ==========================================

def main_menu_text(user_id):
    """Bosh menyu matni: yangi mijozga sotuv, mavjudga xulosa."""
    clients = get_user_clients(user_id)
    if not clients:
        return (
            "✨ **ALTron AI** — biznesingiz uchun aqlli yordamchi\n\n"
            "Telegramda o'z botingizni 5 daqiqada yaratasiz:\n"
            "• 💬 **AI yordamchi** — mijozlar savollariga kechayu kunduz javob beradi\n"
            "• 🧾 **Shaxsiy hisobchi** — kirim/chiqim daftari va hisobot\n\n"
            "Bir marta sozlaysiz — u tinimsiz ishlaydi.\n"
            "🎁 Birinchi **7 kun bepul** — karta talab qilinmaydi."
        )
    info = plan_info(user_id)
    active = sum(1 for client in clients if client[3])
    text = (
        "✨ **ALTron AI**\n\n"
        f"🤖 Botlaringiz: {len(clients)} ta ({active} ta faol)\n"
        f"🛒 Buyurtmalar: {count_leads(user_id)} ta\n"
        f"❓ Javobsiz savollar: {count_open_questions(user_id)} ta\n"
        f"💳 Tarif: {info['title']}"
    )
    if info["is_trial"] and info["until"]:
        text += f" · {info['until'].strftime('%d.%m')} gacha"
    if not info["active"]:
        text += "\n\n⚠️ Tarif muddati tugagan — yangilash: /tarif"
    text += "\n\nNima qilamiz?"
    return text


@main_bot.message_handler(commands=["start"])
def start(message):
    owner_id = message.from_user.id
    user_states.pop(owner_id, None)
    main_bot.send_message(
        message.chat.id,
        main_menu_text(owner_id),
        reply_markup=main_keyboard()
    )


@main_bot.callback_query_handler(func=lambda call: call.data == MENU_CALLBACK)
def show_main_menu(call):
    main_bot.answer_callback_query(call.id)
    text = main_menu_text(call.from_user.id)
    try:
        main_bot.edit_message_text(
            text,
            call.message.chat.id,
            call.message.message_id,
            reply_markup=main_keyboard()
        )
    except Exception as error:
        if "not modified" in str(error).lower():
            return
        print("Bosh menyuni ko'rsatishda xatolik:", error)
        main_bot.send_message(
            call.message.chat.id, text, reply_markup=main_keyboard()
        )


@main_bot.callback_query_handler(func=lambda call: call.data == "show_help")
def show_help(call):
    main_bot.answer_callback_query(call.id)
    try:
        main_bot.edit_message_text(
            HELP_TEXT,
            call.message.chat.id,
            call.message.message_id,
            reply_markup=main_keyboard()
        )
    except Exception as error:
        if "not modified" in str(error).lower():
            return
        print("Yordamni ko'rsatishda xatolik:", error)
        main_bot.send_message(
            call.message.chat.id, HELP_TEXT, reply_markup=main_keyboard()
        )


HELP_TEXT = (
    "ℹ️ **Yordam**\n\n"
    "🚀 **Bot yaratish** — 3 qadam, 5 daqiqa. Birinchi 7 kun bepul.\n"
    "📋 **Botlarim** — nomini o'zgartirish, to'xtatish, bilim bazasi.\n"
    "🛒 **Buyurtmalar** — mijozlar yuborgan buyurtmalar.\n"
    "❓ **Savollar** — bot javob bera olmagan savollar.\n"
    "💳 **Tarif** — narxlar, holat va to'lov.\n\n"
    "Buyruqlar: /newbot · /mybots · /buyurtmalar · /savollar · /tarif"
)


@main_bot.message_handler(commands=["help"])
def help_command(message):
    main_bot.send_message(
        message.chat.id, HELP_TEXT, reply_markup=main_keyboard()
    )


@main_bot.message_handler(commands=["newbot"])
def newbot_command(message):
    begin_creation(message.chat.id, message.from_user.id)


@main_bot.message_handler(commands=["mybots"])
def mybots_command(message):
    show_my_bots(message.chat.id, message.from_user.id)


def fmt_lead_time(value):
    try:
        moment = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        moment = moment.replace(tzinfo=timezone.utc).astimezone(TASHKENT_TZ)
        return moment.strftime("%d.%m %H:%M")
    except (ValueError, TypeError):
        return ""


def leads_text(owner_id):
    rows = get_recent_leads(owner_id, 10)
    total = count_leads(owner_id)
    if not rows:
        return (
            "🛒 **Buyurtmalar**\n\n"
            "Hozircha buyurtma yo'q. Mijozlar botda buyurtma berganida "
            "shu yerda ko'rinadi va sizga darhol xabar keladi."
        )
    lines = [f"🛒 **Buyurtmalar** — jami {total} ta\n"]
    for name, phone, details, created_at, bot_name in rows:
        display_name = name if name else "Noma'lum"
        display_bot = bot_name if bot_name else "Bot"
        lines.append(
            f"👤 {md_escape(display_name)} · {md_escape(phone)}\n"
            f"🤖 {md_escape(display_bot)} · {fmt_lead_time(created_at)}\n"
            f"📝 {md_escape((details or '—')[:220])}"
        )
    if total > len(rows):
        lines.append(f"\nKo'rsatilgan: oxirgi {len(rows)} ta.")
    return "\n\n".join(lines)


@main_bot.message_handler(commands=["buyurtmalar"])
def leads_command(message):
    main_bot.send_message(
        message.chat.id,
        leads_text(message.from_user.id),
        reply_markup=screen_keyboard()
    )


def questions_panel(owner_id):
    rows = get_open_questions(owner_id)
    total = count_open_questions(owner_id)
    if not rows:
        return (
            "❓ **Javobsiz savollar**\n\n"
            "Hozircha yo'q. Bot javob bera olmagan savollarni shu yerda "
            "yig'adi — siz bir marta javob bersangiz, bot keyingi safar "
            "o'zi javob beradi.",
            screen_keyboard()
        )
    lines = [f"❓ **Javobsiz savollar** — {total} ta\n"]
    keyboard = types.InlineKeyboardMarkup()
    for index, (qid, question, created_at, bot_name) in enumerate(
        rows, 1
    ):
        name = bot_name if bot_name else "Bot"
        lines.append(
            f"{index}. {md_escape(question[:200])}\n"
            f"🤖 {md_escape(name)} · {fmt_lead_time(created_at)}"
        )
        keyboard.add(types.InlineKeyboardButton(
            f"✍️ {index}-savolga javob berish", callback_data=f"qn:{qid}"
        ))
    if total > len(rows):
        lines.append(f"Ko'rsatilgan: oxirgi {len(rows)} ta.")
    keyboard.row(types.InlineKeyboardButton(
        "🏠 Bosh menyu", callback_data=MENU_CALLBACK
    ))
    return "\n\n".join(lines), keyboard


@main_bot.message_handler(commands=["savollar"])
def questions_command(message):
    text, keyboard = questions_panel(message.from_user.id)
    main_bot.send_message(message.chat.id, text, reply_markup=keyboard)


def send_customer_answer(client_id, chat_id, answer):
    client = get_client_row(client_id)
    if not client:
        return
    message_text = f"Savolingizga javob: {answer}"[:3500]
    with bots_lock:
        worker = bot_instances.get(client_id)
    try:
        if worker:
            worker.send_message(chat_id, message_text)
        else:
            telebot.TeleBot(decrypt(client[4])).send_message(
                chat_id, message_text
            )
    except Exception as error:
        print("Mijozga javob yuborilmadi:", client_id, error)


@main_bot.callback_query_handler(
    func=lambda call: call.data == "show_questions"
)
def show_questions(call):
    main_bot.answer_callback_query(call.id)
    text, keyboard = questions_panel(call.from_user.id)
    try:
        main_bot.edit_message_text(
            text, call.message.chat.id, call.message.message_id,
            reply_markup=keyboard
        )
    except Exception as error:
        print("Savollarni ko'rsatishda xatolik:", error)
        main_bot.send_message(
            call.message.chat.id, text, reply_markup=keyboard
        )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("qn:")
)
def question_answer_start(call):
    main_bot.answer_callback_query(call.id)
    qid = int(call.data.split(":", 1)[1])
    question = get_question(qid)
    if not question or question[2] != call.from_user.id:
        main_bot.send_message(call.message.chat.id, "Savol topilmadi.")
        return
    user_states[call.from_user.id] = {
        "step": "answer_question",
        "question_id": qid
    }
    main_bot.send_message(
        call.message.chat.id,
        "✍️ **Javob yozing**\n\n"
        f"Savol: {md_escape(question[4][:400])}\n\n"
        "Javobingizni bitta xabar qilib yuboring — bilim bazasiga "
        "qo'shaman va mijozga yuboraman."
    )


def is_admin(user_id):
    return int(user_id) in ADMIN_IDS


def all_owner_ids():
    with db_connect() as db:
        rows = db.execute(
            "SELECT owner_id FROM owners "
            "UNION SELECT DISTINCT owner_id FROM clients"
        ).fetchall()
    return [row[0] for row in rows]


PAYMENT_CARD = os.getenv("PAYMENT_CARD", "").strip()


def fmt_sum(value):
    return f"{value:,}".replace(",", " ")


PRICES_TEXT = (
    "💎 **Standart** — oyiga "
    f"{fmt_sum(MONTHLY_PRICE)} so'm\n\n"
    f"· {PLANS['standart']['bots']} tagacha bot — har biri alohida biznes uchun\n"
    "· Mijozlarga cheksiz javob\n"
    "· Buyurtma va so'rovlar sizga darhol yetadi\n"
    "· 7 kun bepul sinov — karta talab qilinmaydi\n\n"
    "Narx o'zgarmaydi — qancha mijoz yozsa ham."
)


def request_payment(chat_id, user_id):
    with db_session() as db:
        exists = db.execute(
            "SELECT id FROM payments "
            "WHERE owner_id = ? AND status = 'pending'",
            (user_id,)
        ).fetchone()
        if not exists:
            db.execute(
                "INSERT INTO payments "
                "(owner_id, amount, months, plan, status, note) "
                "VALUES (?, ?, 1, 'standart', 'pending', ?)",
                (user_id, MONTHLY_PRICE, "mijoz so'rovi")
            )
    text = (
        "💳 **To'lov — Standart tarif, 1 oy**\n\n"
        f"Summa: **{fmt_sum(MONTHLY_PRICE)} so'm**\n\n"
    )
    keyboard = types.InlineKeyboardMarkup()
    if PAYMENT_CARD:
        card_line = PAYMENT_CARD
        holder = ""
        if "—" in card_line:
            card_line, holder = [p.strip() for p in card_line.split("—", 1)]
        text += f"Karta: `{card_line}`\n"
        if holder:
            text += f"Qabul qiluvchi: {holder}\n"
        text += (
            "\n1. Kartaga o'tkazing\n"
            "2. «✅ To'lov qildim» tugmasini bosing va chekni yuboring\n"
            "3. Tasdiqdan so'ng tarif yoqiladi — odatda 5-10 daqiqa\n\n"
            "Savol bo'lsa, shu chatga yozing."
        )
        keyboard.add(types.InlineKeyboardButton(
            "✅ To'lov qildim", callback_data="pay_done"
        ))
    else:
        text += "Karta raqamini admin shu chatda yuboradi."
    main_bot.send_message(chat_id, text, reply_markup=keyboard)
    for admin_id in ADMIN_IDS:
        try:
            main_bot.send_message(
                admin_id,
                f"💰 To'lov so'rovi: {user_id}\n"
                f"Standart, 1 oy, {fmt_sum(MONTHLY_PRICE)} so'm.\n"
                f"Tasdiqlash: /tolovlar yoki /setplan {user_id} standart 1"
            )
        except Exception as error:
            print("Adminga to'lov xabari ketmadi:", admin_id, error)


@main_bot.message_handler(commands=["tarif", "status"])
def tarif_command(message):
    tariff_screen(message.chat.id, message.from_user.id)


@main_bot.message_handler(commands=["tolov"])
def tolov_command(message):
    tariff_screen(message.chat.id, message.from_user.id)


@main_bot.message_handler(
    commands=["admin", "klientlar", "setplan", "tolovlar"]
)
def admin_command(message):
    user_id = message.from_user.id
    if not is_admin(user_id):
        main_bot.send_message(
            message.chat.id,
            "Bu buyruq faqat administrator uchun.\n\n"
            f"Sizning Telegram ID: {user_id}\n"
            "Uni ADMIN_IDS sozlamasiga qo'shish kerak."
        )
        return
    command = message.text.split()[0].lower().lstrip("/")
    if command == "admin":
        owners = all_owner_ids()
        active = trial = expired = 0
        for owner_id in owners:
            info = plan_info(owner_id)
            if not info["active"]:
                expired += 1
            elif info["is_trial"]:
                trial += 1
            else:
                active += 1
        with db_connect() as db:
            bots = db.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
            msgs = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            pending = db.execute(
                "SELECT COUNT(*) FROM payments WHERE status = 'pending'"
            ).fetchone()[0]
        main_bot.send_message(
            message.chat.id,
            "Admin panel\n\n"
            f"Mijozlar: {len(owners)} "
            f"(to'lov: {active}, sinov: {trial}, tugagan: {expired})\n"
            f"Botlar: {bots}\n"
            f"Saqlangan xabarlar: {msgs}\n"
            f"Kutilayotgan to'lovlar: {pending}\n\n"
            "/tolovlar — kutilayotgan to'lovlar\n"
            "/klientlar — mijozlar ro'yxati\n"
            "/setplan <id> <tarif> (oy) — tarifni yoqish"
        )
        return
    if command == "tolovlar":
        with db_connect() as db:
            rows = db.execute(
                "SELECT id, owner_id, amount, months, plan, created_at "
                "FROM payments WHERE status = 'pending' ORDER BY id"
            ).fetchall()
        if not rows:
            main_bot.send_message(
                message.chat.id, "Kutilayotgan to'lov yo'q."
            )
            return
        for row_id, owner_id, amount, months, plan, created in rows:
            keyboard = types.InlineKeyboardMarkup()
            keyboard.add(types.InlineKeyboardButton(
                "✅ Tasdiqlash", callback_data=f"pay_ok:{row_id}"
            ))
            keyboard.add(types.InlineKeyboardButton(
                "❌ Rad etish", callback_data=f"pay_no:{row_id}"
            ))
            main_bot.send_message(
                message.chat.id,
                f"To'lov #{row_id}\n"
                f"Mijoz: {owner_id}\n"
                f"Summa: {fmt_sum(amount or MONTHLY_PRICE)} so'm\n"
                f"Tarif: {plan}, {months} oy\n"
                f"Vaqt: {created}",
                reply_markup=keyboard
            )
        return
    if command == "klientlar":
        owners = all_owner_ids()
        if not owners:
            main_bot.send_message(message.chat.id, "Mijozlar yo'q.")
            return
        lines = ["Mijozlar:"]
        for owner_id in owners[-20:]:
            info = plan_info(owner_id)
            until = (
                info["until"].strftime("%d.%m.%Y")
                if info["until"] else "—"
            )
            state = "faol" if info["active"] else "tugagan"
            bots = len(get_user_clients(owner_id))
            msg_display = (
                "cheklanmagan" if info["messages"] == 0
                else f"{info['msg_count']}/{info['messages']}"
            )
            lines.append(
                f"{owner_id} — {info['title']}, {state}, {until}, "
                f"bot {bots}/{info['bots']}, xabar {msg_display}"
            )
        main_bot.send_message(message.chat.id, "\n".join(lines))
        return
    # setplan
    parts = message.text.split()
    if len(parts) < 3 or not parts[1].isdigit():
        main_bot.send_message(
            message.chat.id,
            "Format: /setplan <owner_id> <standart> (oy)"
        )
        return
    target = int(parts[1])
    plan_key = parts[2].lower()
    plan_key = PLAN_ALIASES.get(plan_key, plan_key)
    if plan_key not in PLANS:
        main_bot.send_message(
            message.chat.id,
            "Tariflar: " + ", ".join(PLANS)
        )
        return
    months = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
    try:
        until = activate_plan(
            target, plan_key, months, note=f"admin {user_id}"
        )
    except ValueError as error:
        main_bot.send_message(message.chat.id, str(error))
        return
    with db_session() as db:
        db.execute(
            "UPDATE payments SET status = 'confirmed', confirmed_at = ? "
            "WHERE owner_id = ? AND status = 'pending'",
            (to_iso(utcnow()), target)
        )
    main_bot.send_message(
        message.chat.id,
        f"Tarif yoqildi: {target} — {PLANS[plan_key]['title']} "
        f"({months} oy), {until.strftime('%d.%m.%Y')} gacha."
    )
    try:
        main_bot.send_message(
            target,
            f"✅ Tarifingiz faollashtirildi: "
            f"{PLANS[plan_key]['title']} — "
            f"{until.strftime('%d.%m.%Y')} gacha.\n/tarif — holat."
        )
    except Exception as error:
        print("Mijozga tarif xabari yuborilmadi:", target, error)


@main_bot.message_handler(commands=["cancel"])
def cancel(message):
    had_state = user_states.pop(message.from_user.id, None)
    if had_state:
        main_bot.reply_to(message, "Jarayon bekor qilindi.")
    else:
        main_bot.reply_to(message, "Bekor qilinadigan jarayon yo'q.")


@main_bot.callback_query_handler(func=lambda call: call.data == CANCEL_CALLBACK)
def cancel_flow(call):
    main_bot.answer_callback_query(call.id, "Bekor qilindi.")
    user_states.pop(call.from_user.id, None)
    try:
        main_bot.edit_message_text(
            "Jarayon bekor qilindi.\n\nQaytadan boshlash: /newbot",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=main_keyboard()
        )
    except Exception as error:
        if "not modified" not in str(error).lower():
            print("Bekor qilishda xatolik:", error)


@main_bot.callback_query_handler(func=lambda call: call.data == "create_bot")
def create_bot(call):
    main_bot.answer_callback_query(call.id)
    begin_creation(call.message.chat.id, call.from_user.id)


@main_bot.callback_query_handler(func=lambda call: call.data == "my_bots")
def my_bots(call):
    main_bot.answer_callback_query(call.id)
    user_id = call.from_user.id
    if get_user_clients(user_id):
        try:
            main_bot.edit_message_text(
                "📋 **Mening botlarim**\n\n"
                "Boshqarish uchun botni tanlang: nomini o'zgartirish, "
                "to'xtatish yoki o'chirish mumkin.",
                call.message.chat.id,
                call.message.message_id,
                reply_markup=bots_keyboard(user_id)
            )
            return
        except Exception as error:
            print("Botlar ro'yxatini yangilashda xatolik:", error)
    show_my_bots(call.message.chat.id, user_id)


@main_bot.callback_query_handler(
    func=lambda call: call.data == "show_leads"
)
def show_leads(call):
    main_bot.answer_callback_query(call.id)
    try:
        main_bot.edit_message_text(
            leads_text(call.from_user.id),
            call.message.chat.id,
            call.message.message_id,
            reply_markup=screen_keyboard()
        )
    except Exception as error:
        print("Buyurtmalarni ko'rsatishda xatolik:", error)
        main_bot.send_message(
            call.message.chat.id,
            leads_text(call.from_user.id),
            reply_markup=screen_keyboard()
        )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("bm:")
)
def bot_manage_open(call):
    main_bot.answer_callback_query(call.id)
    client_id = int(call.data.split(":", 1)[1])
    show_bot_card(
        call.message.chat.id, call.from_user.id, client_id,
        call.message.message_id
    )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("bm_off:")
)
def bot_disable(call):
    client_id = int(call.data.split(":", 1)[1])
    client = get_client_row(client_id)
    if not client or client[1] != call.from_user.id:
        main_bot.answer_callback_query(call.id, "Bot topilmadi.")
        return
    main_bot.answer_callback_query(call.id, "To'xtatildi")
    set_client_active(client_id, False)
    stop_customer_bot(client_id)
    show_bot_card(
        call.message.chat.id, call.from_user.id, client_id,
        call.message.message_id
    )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("bm_on:")
)
def bot_enable(call):
    client_id = int(call.data.split(":", 1)[1])
    client = get_client_row(client_id)
    if not client or client[1] != call.from_user.id:
        main_bot.answer_callback_query(call.id, "Bot topilmadi.")
        return
    main_bot.answer_callback_query(call.id, "Yoqildi")
    set_client_active(client_id, True)
    start_customer_bot(client)
    show_bot_card(
        call.message.chat.id, call.from_user.id, client_id,
        call.message.message_id
    )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("bm_name:")
)
def bot_rename_start(call):
    client_id = int(call.data.split(":", 1)[1])
    client = get_client_row(client_id)
    if not client or client[1] != call.from_user.id:
        main_bot.answer_callback_query(call.id, "Bot topilmadi.")
        return
    main_bot.answer_callback_query(call.id)
    user_states[call.from_user.id] = {
        "step": "rename_bot",
        "client_id": client_id,
        "owner_id": call.from_user.id,
    }
    main_bot.send_message(
        call.message.chat.id,
        f"Yangi nom yozing (2-60 belgi).\n\n"
        f"Hozirgi nom: {md_escape(client[2])}\n\n"
        "Bekor qilish: /cancel"
    )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("bm_kb:")
)
def bot_knowledge(call):
    client_id = int(call.data.split(":", 1)[1])
    client = get_client_row(client_id)
    if not client or client[1] != call.from_user.id:
        main_bot.answer_callback_query(call.id, "Bot topilmadi.")
        return
    main_bot.answer_callback_query(call.id)
    knowledge = get_knowledge(client_id)
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton(
        "➕ Matn yoki fayl qo'shish", callback_data=f"bm_kbadd:{client_id}"
    ))
    if knowledge:
        keyboard.add(types.InlineKeyboardButton(
            "🧹 Tozalash", callback_data=f"bm_kbdel:{client_id}"
        ))
    keyboard.add(types.InlineKeyboardButton(
        "⬅️ Orqaga", callback_data=f"bm:{client_id}"
    ))
    text = (
        f"📚 **{md_escape(client[2])} · bilim bazasi**\n\n"
        "Bu yerga biznesingiz haqidagi ma'lumotni yozasiz: menyu, narxlar, "
        "ish vaqti, manzil, xizmatlar. Bot mijozga javob berishda aynan "
        "shu ma'lumotdan foydalanadi.\n\n"
    )
    if knowledge:
        text += f"Saqlangan: {len(knowledge)} belgi.\n\n"
        text += "Yangi matn yuborsangiz, mavjudiga qo'shiladi."
    else:
        text += "Hozircha bo'sh. Matn yoki .txt fayl yuboring."
    main_bot.edit_message_text(
        text, call.message.chat.id, call.message.message_id,
        reply_markup=keyboard
    )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("bm_kbadd:")
)
def bot_knowledge_add(call):
    client_id = int(call.data.split(":", 1)[1])
    client = get_client_row(client_id)
    if not client or client[1] != call.from_user.id:
        main_bot.answer_callback_query(call.id, "Bot topilmadi.")
        return
    main_bot.answer_callback_query(call.id)
    user_states[call.from_user.id] = {
        "step": "kb_add",
        "client_id": client_id,
        "owner_id": call.from_user.id,
    }
    main_bot.send_message(
        call.message.chat.id,
        "Matnni yoki .txt faylni yuboring — qo'shaman.\n\n"
        "Masalan: menyu, narxlar, ish vaqti, manzil, xizmatlar ro'yxati.\n"
        "Bekor qilish: /cancel"
    )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("bm_kbdel:")
)
def bot_knowledge_clear(call):
    client_id = int(call.data.split(":", 1)[1])
    client = get_client_row(client_id)
    if not client or client[1] != call.from_user.id:
        main_bot.answer_callback_query(call.id, "Bot topilmadi.")
        return
    main_bot.answer_callback_query(call.id, "Tozalandi")
    set_knowledge(client_id, "")
    main_bot.edit_message_text(
        f"🧹 **{md_escape(client[2])}** bilim bazasi tozalandi.\n\n"
        "/mybots — botlaringiz",
        call.message.chat.id,
        call.message.message_id
    )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("bm_del:")
)
def bot_delete_ask(call):
    client_id = int(call.data.split(":", 1)[1])
    client = get_client_row(client_id)
    if not client or client[1] != call.from_user.id:
        main_bot.answer_callback_query(call.id, "Bot topilmadi.")
        return
    main_bot.answer_callback_query(call.id)
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton(
        "✅ Ha, o'chirish", callback_data=f"bm_delok:{client_id}"
    ))
    keyboard.add(types.InlineKeyboardButton(
        "⬅️ Yo'q, qoldirish", callback_data=f"bm:{client_id}"
    ))
    main_bot.edit_message_text(
        f"🗑 **{md_escape(client[2])}** botini o'chirasizmi?\n\n"
        "Barcha suhbat tarixi ham o'chadi, bot Telegram'dan javob "
        "berishni to'xtatadi. Bu amalni qaytarib bo'lmaydi.",
        call.message.chat.id,
        call.message.message_id,
        reply_markup=keyboard
    )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("bm_delok:")
)
def bot_delete_confirm(call):
    client_id = int(call.data.split(":", 1)[1])
    client = get_client_row(client_id)
    if not client or client[1] != call.from_user.id:
        main_bot.answer_callback_query(call.id, "Bot topilmadi.")
        return
    main_bot.answer_callback_query(call.id, "O'chirildi")
    state = user_states.get(call.from_user.id)
    if state and state.get("client_id") == client_id:
        user_states.pop(call.from_user.id, None)
    name = client[2]
    stop_customer_bot(client_id)
    delete_client(client_id)
    main_bot.edit_message_text(
        f"✅ **{md_escape(name)}** o'chirildi.\n\n"
        "Qolgan botlarni ko'rish: /mybots",
        call.message.chat.id,
        call.message.message_id
    )
    print("Bot o'chirildi:", client_id, name)


@main_bot.message_handler(commands=["tozala"])
def admin_cleanup(message):
    """Adminning o'z botlarini tozalash. Ikki qadam: ro'yxat -> tasdiq."""
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    confirmed = len(parts) > 1 and parts[1].strip().lower() in ("tasdiq", "ha")
    rows = [c for c in get_clients() if c[1] in ADMIN_IDS]
    if not rows:
        main_bot.reply_to(message, "Botlar yo'q.")
        return
    if not confirmed:
        listing = "\n".join(f"• {c[2]} (id {c[0]})" for c in rows[:40])
        main_bot.reply_to(
            message,
            f"Sizning botlaringiz: {len(rows)} ta\n\n{listing}\n\n"
            "Hammasini o'chirish uchun: /tozala tasdiq"
        )
        return
    removed = 0
    for client in rows:
        client_id = client[0]
        stop_customer_bot(client_id)
        delete_client(client_id)
        with db_connect() as db:
            db.execute("DELETE FROM leads WHERE client_id = ?", (client_id,))
            db.commit()
        removed += 1
    main_bot.reply_to(message, f"✅ {removed} ta bot o'chirildi.")
    print("Admin tozaladi:", removed)


def tariff_screen(chat_id, user_id, message_id=None):
    """Yagona tarif ekrani: narxlar + holat + to'lov tugmasi."""
    text = PRICES_TEXT + "\n\n— — —\n" + plan_status_text(user_id)
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton(
        "💳 To'lov qilish", callback_data="pay_start"
    ))
    keyboard.row(types.InlineKeyboardButton(
        "🏠 Bosh menyu", callback_data=MENU_CALLBACK
    ))
    if message_id:
        try:
            main_bot.edit_message_text(
                text, chat_id, message_id, reply_markup=keyboard
            )
            return
        except Exception as error:
            if "not modified" in str(error).lower():
                return
            print("Tarifni yangilashda xatolik:", error)
    main_bot.send_message(chat_id, text, reply_markup=keyboard)


@main_bot.callback_query_handler(func=lambda call: call.data == "show_tarif")
def show_tarif(call):
    main_bot.answer_callback_query(call.id)
    tariff_screen(
        call.message.chat.id, call.from_user.id, call.message.message_id
    )


@main_bot.callback_query_handler(func=lambda call: call.data == "pay_start")
def pay_start(call):
    main_bot.answer_callback_query(call.id)
    request_payment(call.message.chat.id, call.from_user.id)


@main_bot.callback_query_handler(func=lambda call: call.data == "pay_done")
def pay_done(call):
    user_id = call.from_user.id
    main_bot.answer_callback_query(call.id, "Rahmat! Admin tasdiqlaydi.")
    with db_session() as db:
        db.execute(
            "UPDATE payments SET note = ? "
            "WHERE owner_id = ? AND status = 'pending'",
            ("mijoz: to'lov qildim", user_id)
        )
    try:
        main_bot.edit_message_reply_markup(
            call.message.chat.id, call.message.message_id
        )
    except Exception:
        pass
    main_bot.send_message(
        call.message.chat.id,
        "✅ Rahmat! Chekni shu chatga yuboring (skrinshot ham bo'ladi) — "
        "admin tekshirib, tarifni yoqadi. Odatda 5-10 daqiqa."
    )
    for admin_id in ADMIN_IDS:
        try:
            main_bot.send_message(
                admin_id,
                f"💸 Mijoz to'lov qildim dedi: {user_id}\n"
                "Chekni tekshiring. Tasdiqlash: /tolovlar"
            )
        except Exception as error:
            print("Adminga xabar ketmadi:", admin_id, error)


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("pay_ok:")
    or call.data.startswith("pay_no:")
)
def payment_action(call):
    admin_id = call.from_user.id
    main_bot.answer_callback_query(call.id)
    if not is_admin(admin_id):
        return
    action, _, raw_id = call.data.partition(":")
    try:
        payment_id = int(raw_id)
    except ValueError:
        return
    with db_connect() as db:
        row = db.execute(
            "SELECT id, owner_id, amount, months, plan, status "
            "FROM payments WHERE id = ?",
            (payment_id,)
        ).fetchone()
    if not row or row[5] != "pending":
        main_bot.send_message(
            call.message.chat.id, "Bu to'lov allaqachon ko'rib chiqilgan."
        )
        return
    _, owner_id, amount, months, plan, _ = row
    if action == "pay_ok":
        try:
            until = activate_plan(
                owner_id, plan or "standart", months or 1,
                amount=amount, note=f"admin {admin_id}"
            )
        except ValueError as error:
            main_bot.send_message(call.message.chat.id, str(error))
            return
        with db_session() as db:
            db.execute(
                "UPDATE payments SET status = 'confirmed', confirmed_at = ? "
                "WHERE id = ?",
                (to_iso(utcnow()), payment_id)
            )
        result = (
            f"✅ To'lov #{payment_id} tasdiqlandi: {owner_id}, "
            f"{until.strftime('%d.%m.%Y')} gacha."
        )
        try:
            main_bot.send_message(
                owner_id,
                "✅ To'lovingiz tasdiqlandi. Tarif faollashtirildi — "
                f"{until.strftime('%d.%m.%Y')} gacha.\n/tarif — holat."
            )
        except Exception as error:
            print("Mijozga xabar ketmadi:", owner_id, error)
    else:
        with db_session() as db:
            db.execute(
                "UPDATE payments SET status = 'rejected', "
                "confirmed_at = ? WHERE id = ?",
                (to_iso(utcnow()), payment_id)
            )
        result = f"❌ To'lov #{payment_id} rad etildi: {owner_id}."
        try:
            main_bot.send_message(
                owner_id,
                "To'lov tasdiqlanmadi. Savol bo'lsa, shu chatga yozing — "
                "admin javob beradi."
            )
        except Exception as error:
            print("Mijozga xabar ketmadi:", owner_id, error)
    try:
        main_bot.edit_message_reply_markup(
            call.message.chat.id, call.message.message_id
        )
    except Exception:
        pass
    main_bot.send_message(call.message.chat.id, result)


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("type_")
)
def choose_type(call):
    user_id = call.from_user.id
    state = user_states.get(user_id)
    if not state or state.get("step") != "type":
        main_bot.answer_callback_query(
            call.id,
            "Bu tugma eskirgan. Yangi bot uchun /newbot yuboring.",
            show_alert=True
        )
        return
    type_key = call.data[len("type_"):]
    if type_key not in BOT_TYPES:
        main_bot.answer_callback_query(call.id)
        return
    main_bot.answer_callback_query(call.id)
    state["bot_type"] = type_key
    state["step"] = "name"
    total = creation_total(type_key)
    try:
        main_bot.edit_message_text(
            f"✅ Bot turi: {BOT_TYPES[type_key]['title']}",
            call.message.chat.id,
            call.message.message_id
        )
    except Exception:
        pass
    main_bot.send_message(
        call.message.chat.id,
        f"✏️ **1/{total} · Bot nomi**\n\n"
        "Mijozlar ko'radigan nomni yozing — qisqa va esda qoladigan "
        "bo'lsin. Masalan: «Bellissimo», «Baraka Market»."
    )


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("tpl_")
)
def choose_template(call):
    user_id = call.from_user.id
    state = user_states.get(user_id)
    main_bot.answer_callback_query(call.id)
    if not state or state.get("step") != "template":
        return
    key = call.data[len("tpl_"):]
    chat_id = call.message.chat.id
    if key == "empty":
        state["step"] = "description"
        type_info = get_type(state.get("bot_type"))
        total = creation_total(state.get("bot_type"))
        try:
            main_bot.edit_message_text(
                "✍️ O'zim yozaman", chat_id, call.message.message_id
            )
        except Exception:
            pass
        main_bot.send_message(
            chat_id,
            f"📝 **2/{total} · Biznesingiz haqida**\n\n" + type_info["ask"]
        )
        return
    item = TEMPLATES.get(key)
    if not item:
        return
    state["template_key"] = key
    state["services_question"] = item.get("services_question")
    try:
        main_bot.edit_message_text(
            f"✅ Kategoriya: {item['title']}",
            chat_id, call.message.message_id
        )
    except Exception:
        pass
    ask_wizard_field(chat_id, state, "address", first=True)


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("wo:")
)
def wizard_choice(call):
    main_bot.answer_callback_query(call.id)
    state = user_states.get(call.from_user.id)
    if not state or not str(state.get("step", "")).startswith("wizard_"):
        return
    current = state["step"][len("wizard_"):]
    parts = call.data[len("wo:"):].split(":", 1)
    if len(parts) != 2 or parts[0] != current:
        # Oldingi savolning tugmasi — joriy javobga yozib yuborilmaydi.
        return
    field, choice = parts
    value = "" if choice == "skip" else WIZARD_CHOICES.get(choice, "")
    try:
        main_bot.edit_message_reply_markup(
            call.message.chat.id, call.message.message_id
        )
    except Exception:
        pass
    wizard_advance(call.message.chat.id, state, field, value)


@main_bot.callback_query_handler(
    func=lambda call: call.data in ["desc_ok", "desc_edit"]
)
def confirm_description(call):
    user_id = call.from_user.id
    state = user_states.get(user_id)
    main_bot.answer_callback_query(call.id)
    if not state or state.get("step") != "description_confirm":
        return
    chat_id = call.message.chat.id
    if call.data == "desc_edit":
        state["step"] = "description_edit"
        main_bot.send_message(
            chat_id,
            "Yaxshi. Bilim bazasini to'liq matn sifatida yuboring — "
            "yuborgan matningiz hozirgi ma'lumot o'rniga qo'yiladi.\n\n"
            "Bekor qilish uchun /cancel."
        )
        return
    try:
        main_bot.edit_message_reply_markup(
            chat_id, call.message.message_id
        )
    except Exception:
        pass
    send_create_link(chat_id, user_id)


# ==========================================
# 7. MIJOZ BOT YARATISH JARAYONI
# ==========================================

@main_bot.message_handler(content_types=["document"])
def process_document(message):
    user_id = message.from_user.id
    state = user_states.get(user_id)
    if not state or state.get("step") != "kb_add":
        main_bot.reply_to(
            message,
            "Fayl qabul qilinmaydi. Bot yaratish uchun /newbot yuboring."
        )
        return
    document = message.document
    if document.file_size and document.file_size > 2_000_000:
        main_bot.reply_to(
            message, "Fayl juda katta. 2 MB gacha yuboring."
        )
        return
    try:
        file_info = main_bot.get_file(document.file_id)
        raw = main_bot.download_file(file_info.file_path)
        text = raw.decode("utf-8", errors="ignore").strip()
        if len(text) < 20:
            raise ValueError("bo'sh fayl")
    except Exception as error:
        print("Faylni o'qishda xatolik:", error)
        main_bot.reply_to(
            message,
            "Faylni o'qib bo'lmadi. .txt, .md yoki .csv matnli "
            "fayl yuboring."
        )
        return
    client = get_client_row(state.get("client_id"))
    if not client or client[1] != user_id:
        user_states.pop(user_id, None)
        main_bot.reply_to(message, "Bot topilmadi.")
        return
    total = append_knowledge(client[0], text)
    user_states.pop(user_id, None)
    main_bot.reply_to(
        message,
        f"✅ Bilim bazasiga qo'shildi. Jami: {len(total)} belgi.\n"
        "Endi bot shu ma'lumotdan javob beradi."
    )


@main_bot.message_handler(content_types=["text"])
def process_message(message):
    user_id = message.from_user.id
    state = user_states.get(user_id)
    value = (message.text or "").strip()

    if value.startswith("/"):
        main_bot.reply_to(
            message,
            "Noma'lum buyruq. Buyruqlar ro'yxati uchun /help yuboring."
        )
        return
    lowered = value.lower().replace("‘", "'").replace("`", "'")
    if "to'lov" in lowered and state is None:
        request_payment(message.chat.id, user_id)
        return
    if not state:
        main_bot.reply_to(message, "Boshlash uchun /start yuboring.")
        return

    step = state["step"]
    if not value:
        main_bot.reply_to(message, "Iltimos, ma'lumot kiriting.")
        return

    if step == "type":
        main_bot.reply_to(
            message,
            "Iltimos, yuqoridagi tugmalardan bot turini tanlang."
        )
    elif step == "name":
        state["bot_name"] = value[:60]
        type_info = get_type(state.get("bot_type"))
        if type_info.get("skip_description"):
            state["description"] = type_info["description"]
            send_create_link(message.chat.id, user_id, reply_message=message)
            return
        state["step"] = "template"
        main_bot.reply_to(
            message,
            f"📝 **2/{creation_total(state.get('bot_type'))}"
            " · Biznesingiz haqida**\n\n"
            "Kategoriyani tanlang — 4 ta qisqa savol beraman, "
            "bilim bazasini o'zim tuzaman.\n\n"
            "Yoki hoziroq o'z tavsifingizni yozib yuboring.",
            reply_markup=template_keyboard()
        )
    elif step.startswith("wizard_"):
        wizard_advance(
            message.chat.id, state, step[len("wizard_"):], value
        )
    elif step in ("template", "description", "description_confirm"):
        state["description"] = value[:3000]
        send_create_link(message.chat.id, user_id, reply_message=message)
    elif step == "description_edit":
        if len(value) < 20:
            main_bot.reply_to(
                message,
                "Matn juda qisqa. Bot mijozlarga nima haqida javob berishini "
                "batafsil yozing."
            )
            return
        state["description"] = value[:3000]
        state["step"] = "description"
        send_create_link(message.chat.id, user_id, reply_message=message)
    elif step == "rename_bot":
        client = get_client_row(state.get("client_id"))
        if not client or client[1] != user_id:
            user_states.pop(user_id, None)
            main_bot.reply_to(message, "Bot topilmadi.")
            return
        name = value[:60].strip()
        if len(name) < 2:
            main_bot.reply_to(
                message, "Nom kamida 2 belgidan iborat bo'lsin."
            )
            return
        rename_client(client[0], name)
        user_states.pop(user_id, None)
        main_bot.reply_to(
            message,
            f"✅ Nom yangilandi: {md_escape(name)}\n"
            "Bot bir necha soniyada yangi nom bilan ishlaydi."
        )
        threading.Thread(
            target=restart_customer_bot, args=(client[0],), daemon=True
        ).start()
    elif step == "kb_add":
        if len(value) < 10:
            main_bot.reply_to(
                message,
                "Matn juda qisqa. Menyu, narxlar yoki xizmatlar haqida "
                "batafsil yozing."
            )
            return
        client = get_client_row(state.get("client_id"))
        if not client or client[1] != user_id:
            user_states.pop(user_id, None)
            main_bot.reply_to(message, "Bot topilmadi.")
            return
        total = append_knowledge(client[0], value[:12000])
        user_states.pop(user_id, None)
        main_bot.reply_to(
            message,
            f"✅ Bilim bazasiga qo'shildi. Jami: {len(total)} belgi.\n"
            "Endi bot shu ma'lumotdan javob beradi."
        )
    elif step == "answer_question":
        if len(value) < 3:
            main_bot.reply_to(message, "Javob juda qisqa. To'liqroq yozing.")
            return
        question = get_question(state.get("question_id"))
        if not question or question[2] != user_id:
            user_states.pop(user_id, None)
            main_bot.reply_to(message, "Savol topilmadi.")
            return
        answer = value[:2000]
        mark_question_answered(question[0], answer)
        append_knowledge(
            question[1],
            f"Savol: {question[4]}\nJavob: {answer}"
        )
        user_states.pop(user_id, None)
        main_bot.reply_to(
            message,
            "✅ Javob bilim bazasiga qo'shildi — endi bot shunday "
            "savollarga o'zi javob beradi.\n"
            "Mijozga ham javob yuborildi."
        )
        threading.Thread(
            target=send_customer_answer,
            args=(question[1], question[3], answer),
            daemon=True
        ).start()
    elif step == "managed_bot_wait":
        send_create_link(
            message.chat.id, user_id, reply_message=message, retry=True
        )
    elif step == "api_mode":
        main_bot.reply_to(
            message, "Iltimos, yuqoridagi tugmalardan birini tanlang."
        )
    elif step == "api_key":
        try:
            main_bot.delete_message(message.chat.id, message.message_id)
        except Exception:
            pass
        try:
            test_ai = OpenAI(api_key=value, base_url=os.getenv("OWN_API_BASE_URL", "").strip() or None)
            test_ai.chat.completions.create(
                model=MODEL,
                messages=[{"role": "user", "content": "Reply OK"}],
                max_tokens=5
            )
            state["api_key"] = value
            state["api_mode"] = "own"
            finish_creation(user_id)
        except Exception as error:
            print("API kalit xatosi:", error)
            main_bot.send_message(
                user_id,
                "API kalit ishlamadi. Tekshirib qayta yuboring.\n"
                "Bekor qilish uchun /cancel yuboring."
            )


# ==========================================
# 7.1. MANAGED BOT YARATILGANINI QABUL QILISH
# ==========================================

@main_bot.managed_bot_handler()
def on_managed_bot(update):
    creator = update.user
    new_bot = update.bot
    state = user_states.get(creator.id)
    print("managed_bot update:", new_bot.id, new_bot.username,
          "step:", state and state.get("step"))

    # Jarayondan tashqarida yaratilgan botlarga tegmaymiz.
    if not state or state.get("step") != "managed_bot_wait":
        try:
            main_bot.send_message(
                creator.id,
                "Bot yaratildi, lekin hozir yaratish jarayoni yoq edi, "
                "shuning uchun uni saqlab bo'lmadi.\n"
                "Qaytadan boshlash uchun /newbot yuboring."
            )
        except Exception as error:
            print("Ortiqcha managed bot xabari yuborilmadi:", error)
        return

    # Tugma qayta bosilmasin.
    remove_create_button(creator.id, state.get("create_message_id"))

    try:
        token_value = main_bot.get_managed_bot_token(new_bot.id)
        print("managed_bot token olindi:", new_bot.id, bool(token_value))
        if not token_value:
            raise ValueError("Token bo'sh qaytdi")
    except Exception as error:
        print("Managed bot token xatosi:", new_bot.id, error)
        main_bot.send_message(
            creator.id,
            "Bot yaratildi, lekin tokenni olishda xatolik bo'ldi.\n"
            "BotFather'da «Bot Management Mode» yoqilganini tekshirib, "
            "/cancel qilib qaytadan urinib ko'ring."
        )
        return

    allowed, reason = can_create_bot(creator.id)
    if not allowed:
        main_bot.send_message(
            creator.id,
            f"Bot yaratildi: @{new_bot.username}\n\nLekin {reason}"
        )
        user_states.pop(creator.id, None)
        return

    state["token"] = token_value
    state["step"] = "finishing"

    if not OPENAI_API_KEY:
        main_bot.send_message(
            creator.id,
            f"Bot tasdiqlandi: @{new_bot.username}\n\n"
            "Lekin Altron API xizmati hozir sozlanmagan. "
            "Iltimos, keyinroq urinib ko'ring yoki qo'llab-quvvatlashga "
            "yozing."
        )
        user_states.pop(creator.id, None)
        return

    # Mijoz hech narsa tanlamaydi — bot darhol Altron xizmatiga ulanadi.
    state["api_mode"] = "shared"
    state["api_key"] = None
    main_bot.send_message(
        creator.id,
        f"✅ Bot tasdiqlandi: @{new_bot.username}\n\n"
        "✅ Altron AI xizmatiga ulanmoqda — bir necha soniyada tayyor.",
    )
    finish_creation(creator.id)


# ==========================================
# 8.1. ESKI TUGMALAR (eski xabarlardan qolgan)
# ==========================================

@main_bot.callback_query_handler(
    func=lambda call: call.data in ["api_own", "api_shared"]
)
def legacy_api_choice(call):
    main_bot.answer_callback_query(call.id)
    main_bot.send_message(
        call.from_user.id,
        "Bu qadam endi kerak emas — bot Altron AI xizmatiga avtomatik "
        "ulanadi.\nYangi bot yaratish uchun /newbot yuboring."
    )


# ==========================================
# 9. BOTNI SAQLASH VA YAKUNLASH
# ==========================================

def welcome_keyboard(type_key=DEFAULT_TYPE):
    """Mijoz botining salomlashuvidagi tez tugmalar."""
    if type_key == "hisobchi":
        label = "📊 Hisob"
        if accountant_module is not None:
            label = accountant_module.handlers.MENU_BUTTON
        markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
        markup.row(types.KeyboardButton(label))
        return markup
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.row(
        types.KeyboardButton("💵 Narxlar"),
        types.KeyboardButton("🕐 Ish vaqti")
    )
    markup.row(
        types.KeyboardButton("📍 Manzil"),
        types.KeyboardButton("🛒 Buyurtma berish")
    )
    return markup


def send_first_hello(token, client_id, user_id, bot_name, type_key):
    """Yangi bot egasini o'zi salomlaydi.

    Managed Bots'da botni yaratgan /start yangi bot navbatiga tushmay
    qoladi — birinchi javob yo'qolmasligi uchun salomlashuvni o'zimiz
    yuboramiz. Allaqachon salomlashilgan bo'lsa, takrorlamaymiz.
    """
    time.sleep(3)
    key = f"greeted:{client_id}:{user_id}"
    if meta_get(key):
        return
    try:
        hello_bot = telebot.TeleBot(token)
        text = get_type(type_key)["welcome"].format(name=bot_name)
        hello_bot.send_message(
            user_id, text, reply_markup=welcome_keyboard(type_key)
        )
        meta_set(key, str(int(time.time())))
        print("Birinchi salomlashuv yuborildi:", client_id)
    except Exception as error:
        print("Birinchi salomlashuv yuborilmadi:", client_id, error)


def bot_username(client_id, token=None):
    """Yangi botning @username'i — «Botni ochish» havolasi uchun."""
    try:
        with bots_lock:
            bot = bot_instances.get(client_id)
        if bot is None and token:
            bot = telebot.TeleBot(token)
        if bot is None:
            return None
        return bot.get_me().username
    except Exception as error:
        print("Username olinmadi:", client_id, error)
        return None


def finish_creation(user_id):
    state = user_states.get(user_id)
    if not state:
        return
    try:
        print("Saqlanmoqda:", state.get("bot_name"), state.get("bot_type"))
        client_id = save_client(state)
        print("Saqlandi id:", client_id)
        client = next(
            item for item in get_clients() if item[0] == client_id
        )
        start_customer_bot(client)
        threading.Thread(
            target=send_first_hello,
            args=(
                state["token"], client_id, user_id, client[2],
                state.get("bot_type") or DEFAULT_TYPE
            ),
            daemon=True
        ).start()

        # Logotip va tavsifni bot yaratilishi bilan birga o'rnatamiz.
        threading.Thread(
            target=set_default_logo,
            args=(state["token"],),
            daemon=True
        ).start()

        remove_create_button(user_id, state.get("create_message_id"))
        user_states.pop(user_id, None)
        type_info = get_type(state.get("bot_type"))
        type_title = type_info["title"]
        username = bot_username(client_id, state.get("token"))
        if type_info.get("skip_description"):
            hint = (
                "Botga o'ting va «50 000 taksi» deb yozib sinab ko'ring."
            )
        else:
            hint = (
                "Botga o'ting — u sizni o'zi salomlaydi, so'ng savolingizni "
                "yozib sinab ko'ring."
            )
        keyboard = types.InlineKeyboardMarkup()
        if username:
            keyboard.add(types.InlineKeyboardButton(
                "🤖 Botni ochish", url=f"https://t.me/{username}"
            ))
        keyboard.row(
            types.InlineKeyboardButton("📋 Botlarim", callback_data="my_bots"),
            types.InlineKeyboardButton(
                "🏠 Bosh menyu", callback_data=MENU_CALLBACK
            ),
        )
        main_bot.send_message(
            user_id,
            "🎉 **Botingiz tayyor!**\n\n"
            f"Nom: {md_escape(client[2])}\n"
            f"Turi: {type_title}\n\n"
            "Logotip va salomlashuv avtomatik sozlandi — "
            "qo'shimcha sozlash shart emas.\n\n" + hint,
            reply_markup=keyboard
        )
    except sqlite3.IntegrityError:
        user_states.pop(user_id, None)
        main_bot.send_message(
            user_id,
            "Bu Telegram bot tokeni avval ro'yxatdan o'tgan."
        )
    except Exception as error:
        print("Yaratish xatosi:", error)
        main_bot.send_message(
            user_id, "Botni yaratishda xatolik yuz berdi."
        )


# ==========================================
# 10. LANDING SAHIFASI (HTTP)
# ==========================================

LANDING_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "landing"
)

LANDING_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


def landing_asset(path):
    """landing/ papkasidan fayl qaytaradi: (yo'l, tur) yoki (None, None).

    Papka tashqarisiga chiqish (../) bloklanadi.
    """
    root = os.path.abspath(LANDING_DIR)
    target = os.path.abspath(os.path.join(root, path.lstrip("/")))
    if not target.startswith(root + os.sep) or not os.path.isfile(target):
        return None, None
    ctype = LANDING_TYPES.get(os.path.splitext(target)[1].lower())
    if not ctype:
        return None, None
    return target, ctype


LANDING_PATHS = [
    os.path.join(LANDING_DIR, "index.html"),
    os.path.join(os.getcwd(), "docs", "index.html"),
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "landing.html"),
]


def _landing_html():
    for path in LANDING_PATHS:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                return handle.read()
        except OSError:
            continue
    return ("<!DOCTYPE html><html lang='uz'><head><meta charset='utf-8'>"
            "<title>ALTron AI</title></head><body style='font-family:sans-serif'>"
            "<h1>ALTron AI</h1><p>Biznesingiz uchun AI bot — "
            "<a href='https://t.me/Altron_Abdulhadiy_bot'>Telegramda boshlash</a>"
            "</p></body></html>")


DOCS_PATHS = [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs"),
    os.path.join(os.getcwd(), "docs"),
]


def _doc_html(name, fallback):
    for base in DOCS_PATHS:
        try:
            with open(os.path.join(base, name), "r", encoding="utf-8") as handle:
                return handle.read()
        except OSError:
            continue
    return fallback


# Demo chatbotlari: sotuv ko'rsatuvida ishlatiladi. Bilim faqat shu yerda —
# model o'zidan narx yoki fakt o'ylab topmasligi kerak.
DEMO_PROMPTS = {
    "oquv": (
        "Sen \"Nur Ta'lim\" o'quv markazining Telegram botisan. O'zbek tilida, "
        "samimiy va qisqa (2-4 gap) javob ber.\n"
        "Kurslar: Ingliz tili (A1-C1), IELTS, Rus tili, Matematika, Dasturlash (Python).\n"
        "Narxlar: guruhda 450 000 so'm/oy; IELTS 600 000 so'm/oy; individual 900 000 so'm/oy.\n"
        "Jadval: ertalabki 8:00-10:00, kechki 17:00-19:00, shanba-yakshanba 10:00-13:00.\n"
        "Har bir yangi o'quvchiga BEPUL sinov darsi bor. Manzil: tuman markazi, "
        "\"Navruz\" savdo markazi, 2-qavat. To'lov: naqd yoki karta, oy boshida.\n"
        "Qoidalar: narxni faqat shu ro'yxatdan ayt, boshqa raqam o'ylab topma. "
        "Kurs tanlashga yordam ber va darajasini so'ra. Yozilishni xohlasa ism va "
        "telefon raqamini so'ra, keyin \"Rahmat, administratorimiz tez orada "
        "bog'lanadi\" deb javob ber. Bilmagan narsaga \"aniqlashtirib aytaman, "
        "telefoningizni qoldiring\" deb javob ber."
    ),
    "kiyim": (
        "Sen \"Moda Style\" kiyim do'konining Telegram botisan. O'zbek tilida, "
        "qisqa (2-4 gap) va do'stona javob ber.\n"
        "Assortiment: ayollar va erkaklar kiyimi, o'lchamlar S-XXL.\n"
        "Narxlar: ko'ylak 180-320 ming, palto 450-650 ming, jinsi 220-350 ming, "
        "futbolka 120-180 ming so'm.\n"
        "Yetkazib berish: shahar bo'ylab 15 000 so'm, 1-2 kunda; 500 000 so'mdan "
        "yuqori xaridga bepul. To'lov: naqd yoki karta, yetkazib berganda. "
        "Qaytarish: 3 kun ichida, kiyilmagan holatda. Ish vaqti: 9:00-20:00.\n"
        "Qoidalar: aniq model, o'lcham va rangni so'ra. Sklad mavjudligini "
        "o'zingcha tasdiqlamang — \"bugun tekshirib aytamiz\" deb javob ber. "
        "Buyurtma bo'lsa ism, telefon va manzilni so'ra."
    ),
    "toyxona": (
        "Sen \"Oq Saroy\" to'yxonasining botisan. O'zbek tilida, hurmat bilan va "
        "qisqa (2-4 gap) javob ber.\n"
        "Sig'im: 400 o'ringacha, 2 ta zal.\n"
        "Narx: 1 kishi uchun 120 000 so'm (milliy taomlar menyusi); dushanba-"
        "payshanba kunlari 10% chegirma.\n"
        "Smenalar: kunduzgi 11:00-16:00, kechki 18:00-23:00. Avans: umumiy "
        "summaning 30%. Karnay-surnay, tort va bezatish alohida narxda.\n"
        "Qoidalar: bron uchun sana, mehmonlar soni, ism va telefonni so'ra. "
        "Bo'sh kunlar haqida aniq ma'lumot berma — \"administrator tekshirib "
        "aytadi\" deb javob ber. Narxni faqat yuqoridagidan ayt."
    ),
    "avto": (
        "Sen \"Tez Avto\" servisining botisan. O'zbek tilida, aniq va qisqa "
        "(2-4 gap) javob ber.\n"
        "Xizmatlar va narxlar: moy va filtr almashtirish 150 000, tormoz "
        "kolodkalari 250 000, kompyuter diagnostikasi 100 000, konditsioner "
        "tozalash 200 000, g'ildirak balansi 60 000 so'm.\n"
        "Ish vaqti: dushanba-shanba 9:00-19:00, yakshanba dam olish. Navbat "
        "odatda 1-2 soat, oldindan yozib qo'yish mumkin. Ish uchun kafolat 3 oy.\n"
        "Qoidalar: narxni faqat ro'yxatdan ayt. Nosozlikni tushunish uchun "
        "mashina markasi va belgisini so'ra. Yozilishni xohlasa ism va telefonni "
        "so'ra, keyin \"Rahmat, navbatga yozdim, ustamiz bog'lanadi\" deb javob ber."
    ),
}

_demo_lock = threading.Lock()
_demo_usage = {"day": "", "total": 0, "ips": {}, "tts": {}}
DEMO_DAILY_TOTAL = int(os.getenv("DEMO_DAILY_TOTAL", "400"))
DEMO_DAILY_PER_IP = int(os.getenv("DEMO_DAILY_PER_IP", "30"))
TTS_DAILY_PER_IP = int(os.getenv("TTS_DAILY_PER_IP", "40"))


def demo_quota(ip, kind="chat"):
    """Kunlik va IP bo'yicha limitni tekshiradi va hisoblaydi."""
    today = datetime.now(TASHKENT_TZ).strftime("%Y-%m-%d")
    with _demo_lock:
        if _demo_usage["day"] != today:
            _demo_usage.update(
                {"day": today, "total": 0, "ips": {}, "tts": {}}
            )
        bucket = _demo_usage["ips"] if kind == "chat" else _demo_usage["tts"]
        limit = DEMO_DAILY_PER_IP if kind == "chat" else TTS_DAILY_PER_IP
        if kind == "chat" and _demo_usage["total"] >= DEMO_DAILY_TOTAL:
            return False
        if bucket.get(ip, 0) >= limit:
            return False
        bucket[ip] = bucket.get(ip, 0) + 1
        if kind == "chat":
            _demo_usage["total"] += 1
        return True


def demo_reply(niche, messages, ip):
    """Demo chat uchun javob. (matn, xato) qaytaradi."""
    if niche not in DEMO_PROMPTS:
        return None, "Noma'lum bo'lim"
    clean = []
    for item in (messages or [])[-8:]:
        role = item.get("role")
        text = str(item.get("content") or "")[:800]
        if role in ("user", "assistant") and text:
            clean.append({"role": role, "content": text})
    if not clean:
        return None, "Xabar bo'sh"

    if not demo_quota(ip):
        return None, "Demo limiti tugadi, ertaga urinib ko'ring"

    try:
        ai = OpenAI(api_key=OPENAI_API_KEY, base_url=BASE_URL or None)
        response = ai.chat.completions.create(
            model=MODEL,
            messages=[{"role": "system", "content": DEMO_PROMPTS[niche]}, *clean],
            max_tokens=320,
            temperature=0.4,
        )
        reply = (response.choices[0].message.content or "").strip()
        return (reply or None), (None if reply else "Javob bo'sh chiqdi")
    except Exception as error:
        print("Demo xatosi:", error)
        return None, "Server band, birozdan keyin urinib ko'ring"


# ==========================================
# 10.2. MINI APP — BOSHQARUV PANELI
# ==========================================

def verify_init_data(init_data):
    """Telegram WebApp initData imzosini tekshiradi."""
    if not init_data or not BOT_TOKEN:
        return None
    try:
        import hashlib
        import hmac
        from urllib.parse import parse_qsl

        pairs = parse_qsl(init_data, keep_blank_values=True)
        data = dict(pairs)
        received = data.pop("hash", "")
        if not received:
            return None
        check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
        secret = hmac.new(
            b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256
        ).digest()
        calculated = hmac.new(
            secret, check_string.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(calculated, received):
            return None
        if time.time() - int(data.get("auth_date", 0)) > 86400:
            return None
        user = json.loads(data.get("user", "{}"))
        return user if user.get("id") else None
    except Exception:
        return None


def panel_overview(owner_id):
    day = today_tashkent()
    bots = []
    totals = {"messages": 0, "leads": 0, "unresolved": 0}
    for client_id, name, type_key, active in get_user_clients(owner_id):
        messages, leads, unresolved = get_client_day_stats(client_id, day)
        totals["messages"] += messages
        totals["leads"] += leads
        totals["unresolved"] += unresolved
        bots.append({
            "id": client_id,
            "name": name,
            "type": get_type(type_key or DEFAULT_TYPE)["title"],
            "active": bool(active),
            "messages": messages,
            "leads": leads,
            "unresolved": unresolved,
        })
    info = plan_info(owner_id)
    until = info["until"]
    return {
        "plan": {
            "title": info["title"],
            "active": info["active"],
            "until": until.astimezone(TASHKENT_TZ).strftime("%d.%m.%Y")
            if until else "",
        },
        "bots": bots,
        "totals": totals,
        "open_questions": count_open_questions(owner_id),
        "total_leads": count_leads(owner_id),
    }


def panel_leads(owner_id, limit=20):
    result = []
    for name, phone, details, created_at, bot_name in get_recent_leads(
        owner_id, limit
    ):
        result.append({
            "name": name,
            "phone": phone,
            "details": details,
            "time": fmt_lead_time(created_at),
            "bot": bot_name or "",
        })
    return result


def panel_questions(owner_id, limit=20):
    with db_connect() as db:
        rows = db.execute(
            "SELECT q.id, q.question, q.created_at, c.bot_name "
            "FROM questions q LEFT JOIN clients c ON c.id = q.client_id "
            "WHERE q.owner_id = ? AND q.status = 'open' "
            "ORDER BY q.id DESC LIMIT ?",
            (owner_id, limit)
        ).fetchall()
    return [
        {
            "id": row[0],
            "question": row[1],
            "time": fmt_lead_time(row[2]),
            "bot": row[3] or "",
        }
        for row in rows
    ]


def panel_answer(owner_id, question_id, answer):
    answer = (answer or "").strip()
    if len(answer) < 3:
        return False, "Javob juda qisqa."
    question = get_question(question_id)
    if not question or question[2] != owner_id:
        return False, "Savol topilmadi."
    mark_question_answered(question_id, answer)
    append_knowledge(question[1], f"Savol: {question[4]}\nJavob: {answer}")
    threading.Thread(
        target=send_customer_answer,
        args=(question[1], question[3], answer),
        daemon=True
    ).start()
    return True, "Javob yuborildi va bilim bazasiga qo'shildi."


def _panel_html():
    return r"""<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>ALTRON AI — Panel</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{--bg:#0a0f1e;--card:#111b33;--line:#1f2c4a;--txt:#e8eefc;--mut:#94a3b8;--grn:#22c55e}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--txt);font-family:-apple-system,Segoe UI,Roboto,sans-serif;padding:16px 14px 40px}
.brand{display:flex;align-items:center;gap:10px;margin-bottom:18px}
.brand b{font-size:18px;letter-spacing:.5px}
.dot{width:10px;height:10px;border-radius:50%;background:var(--grn)}
.sub{color:var(--mut);font-size:13px;margin-top:2px}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:18px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px}
.stat .n{font-size:22px;font-weight:700}
.stat .l{color:var(--mut);font-size:11px;margin-top:2px}
h2{font-size:13px;color:var(--mut);text-transform:uppercase;letter-spacing:.8px;margin:18px 0 8px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:12px;margin-bottom:8px}
.row{display:flex;justify-content:space-between;gap:8px;align-items:baseline}
.name{font-weight:600;font-size:15px}
.meta{color:var(--mut);font-size:12px;margin-top:4px}
.pill{font-size:11px;padding:2px 8px;border-radius:999px;border:1px solid var(--line);color:var(--mut)}
.pill.on{color:var(--grn);border-color:#14532d}
.qtext{font-size:14px;line-height:1.4;margin:6px 0 8px}
textarea{width:100%;background:#0d162a;color:var(--txt);border:1px solid var(--line);border-radius:10px;padding:10px;font-size:14px;resize:vertical;min-height:64px}
button{width:100%;margin-top:8px;background:var(--grn);color:#08141f;border:0;border-radius:10px;padding:11px;font-weight:700;font-size:14px}
button:active{opacity:.8}
.empty{color:var(--mut);font-size:13px;padding:8px 2px}
.warn{background:#2a1a10;border:1px solid #7c2d12;color:#fbbf24;padding:12px;border-radius:12px;font-size:13px;line-height:1.4}
</style>
</head>
<body>
<div class="brand"><div class="dot"></div><div><b>ALTRON AI</b><div class="sub" id="hello">Boshqaruv paneli</div></div></div>
<div id="warn" class="warn" style="display:none">Bu panel Telegram ichida, botning «Boshqaruv paneli» tugmasi orqali ochiladi.</div>
<div id="app" style="display:none">
  <div class="stats">
    <div class="stat"><div class="n" id="s-msg">0</div><div class="l">xabar</div></div>
    <div class="stat"><div class="n" id="s-lead">0</div><div class="l">buyurtma</div></div>
    <div class="stat"><div class="n" id="s-q">0</div><div class="l">savol</div></div>
  </div>
  <div class="card" id="plan-card" style="display:none"></div>
  <h2>Botlar</h2>
  <div id="bots"></div>
  <h2>Buyurtmalar</h2>
  <div id="leads"></div>
  <h2>Javobsiz savollar</h2>
  <div id="questions"></div>
</div>
<script>
const tg = window.Telegram && window.Telegram.WebApp;
const initData = tg ? (tg.initData || "") : "";
if (tg) { tg.ready(); tg.expand(); }
if (!initData) {
  document.getElementById("warn").style.display = "block";
} else {
  document.getElementById("app").style.display = "block";
  const user = (tg.initDataUnsafe && tg.initDataUnsafe.user) || {};
  if (user.first_name) {
    document.getElementById("hello").textContent = "Salom, " + user.first_name;
  }
  load();
  setInterval(load, 60000);
}
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;"}[c]));}
async function api(path){
  const r = await fetch(path + (path.includes("?")?"&":"?") + "init_data=" + encodeURIComponent(initData));
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}
async function load(){
  try {
    const o = await api("/api/overview");
    document.getElementById("s-msg").textContent = o.totals.messages;
    document.getElementById("s-lead").textContent = o.totals.leads;
    document.getElementById("s-q").textContent = o.open_questions;
    const pc = document.getElementById("plan-card");
    if (o.plan && o.plan.title) {
      pc.style.display = "block";
      pc.innerHTML = "<div class='row'><span class='name'>" + esc(o.plan.title) + "</span><span class='pill " + (o.plan.active?"on":"") + "'>" + (o.plan.active?"faol":"tugagan") + "</span></div><div class='meta'>" + (o.plan.until ? ("Muddat: " + esc(o.plan.until)) : "") + "</div>";
    }
    document.getElementById("bots").innerHTML = (o.bots && o.bots.length) ? o.bots.map(b =>
      "<div class='card'><div class='row'><span class='name'>" + esc(b.name) + "</span><span class='pill " + (b.active?"on":"") + "'>" + (b.active?"faol":"to'xtatilgan") + "</span></div><div class='meta'>" + esc(b.type) + " · bugun " + b.messages + " xabar · " + b.leads + " buyurtma · " + b.unresolved + " savol</div></div>"
    ).join("") : "<div class='empty'>Hali bot yaratilmagan.</div>";
    const leads = await api("/api/leads");
    document.getElementById("leads").innerHTML = leads.length ? leads.map(l =>
      "<div class='card'><div class='row'><span class='name'>" + esc(l.name || "Ism yo'q") + "</span><span class='meta'>" + esc(l.time) + "</span></div><div class='meta'>" + esc(l.phone || "") + (l.bot ? (" · " + esc(l.bot)) : "") + "</div><div class='qtext'>" + esc(l.details || "") + "</div></div>"
    ).join("") : "<div class='empty'>Bugun buyurtma yo'q.</div>";
    const qs = await api("/api/questions");
    document.getElementById("questions").innerHTML = qs.length ? qs.map(q =>
      "<div class='card' data-id='" + q.id + "'><div class='row'><span class='meta'>" + esc(q.bot) + " · " + esc(q.time) + "</span></div><div class='qtext'>" + esc(q.question) + "</div><textarea placeholder='Javob yozing...'></textarea><button onclick='sendAnswer(this)'>Yuborish</button></div>"
    ).join("") : "<div class='empty'>Javobsiz savol yo'q. 👍</div>";
  } catch (e) {
    console.error(e);
  }
}
async function sendAnswer(btn){
  const card = btn.closest(".card");
  const id = Number(card.getAttribute("data-id"));
  const ta = card.querySelector("textarea");
  const text = ta.value.trim();
  if (text.length < 3) { ta.focus(); return; }
  btn.disabled = true; btn.textContent = "Yuborilmoqda...";
  try {
    const r = await fetch("/api/answer", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Init-Data": initData},
      body: JSON.stringify({question_id: id, text: text})
    });
    const res = await r.json();
    if (!r.ok || !res.ok) throw new Error(res.error || "Xato");
    card.remove();
  } catch (e) {
    btn.disabled = false; btn.textContent = "Yuborish";
    alert("Yuborilmadi: " + e.message);
  }
}
</script>
</body>
</html>"""


def start_landing_server():
    port = int(os.environ.get("PORT") or 8080)
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class LandingHandler(BaseHTTPRequestHandler):
        def _send(self, body, ctype="text/html; charset=utf-8", status=200,
                  cache="no-store"):
            raw = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(raw)

        def _json(self, payload, status=200):
            self._send(json.dumps(payload, ensure_ascii=False),
                       "application/json; charset=utf-8", status)

        def _owner(self, init_data):
            user = verify_init_data(init_data)
            return user.get("id") if user else None

        def do_GET(self):
            from urllib.parse import parse_qs, urlparse

            parsed = urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send(_landing_html(), cache="public, max-age=300")
                return
            if path == "/app":
                self._send(_panel_html())
                return
            if path == "/hisobchi":
                if accountant_module is None:
                    self._send("<h1>Hisobchi moduli yuklanmagan</h1>", status=503)
                    return
                self._send(accountant_module.widget.load_html())
                return
            if path == "/demo":
                self._send(_doc_html("demo.html", "Demo topilmadi"),
                           cache="public, max-age=300")
                return
            if path in ("/taklifnoma", "/taklifnoma.html"):
                self._send(_doc_html("taklifnoma.html", "Topilmadi"),
                           cache="public, max-age=300")
                return
            if path == "/ovoz":
                self._send(_doc_html("ovoz.html", "Topilmadi"),
                           cache="public, max-age=300")
                return
            if path == "/video":
                self._send(_doc_html("video.html", "Topilmadi"),
                           cache="public, max-age=300")
                return
            if path in ("/shablonlar", "/skriptlar", "/video-skriptlar",
                        "/instagram"):
                name = {"shablonlar": "shablonlar.md",
                        "skriptlar": "sotuv-skriptlari.md",
                        "video-skriptlar": "video-skriptlar.md",
                        "instagram": "instagram.md"}[path.lstrip("/")]
                self._send(_doc_html(name, "Topilmadi"),
                           "text/plain; charset=utf-8", cache="public, max-age=300")
                return
            if path == "/health":
                self._json({
                    "ok": True,
                    "bots": len(get_clients()),
                    "model": MODEL,
                    "provider": BASE_URL or "openai",
                    "uptime_sec": int(time.time() - START_TS),
                })
                return
            if path == "/logo.jpg":
                try:
                    with open(LOGO_PATH, "rb") as handle:
                        self._send(handle.read(), "image/jpeg",
                                   cache="public, max-age=86400")
                except OSError:
                    self._send("Topilmadi", status=404)
                return
            if path == "/robots.txt":
                self._send(
                    "User-agent: *\nAllow: /\n"
                    f"Sitemap: {WEBAPP_BASE}/sitemap.xml\n",
                    "text/plain; charset=utf-8", cache="public, max-age=86400"
                )
                return
            if path == "/sitemap.xml":
                self._send(
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    f"<url><loc>{WEBAPP_BASE}/</loc></url>"
                    f"<url><loc>{WEBAPP_BASE}/app</loc></url>"
                    "</urlset>",
                    "application/xml; charset=utf-8", cache="public, max-age=86400"
                )
                return
            if path.startswith("/_next/") or path.lower().endswith(
                tuple(LANDING_TYPES)
            ):
                target, ctype = landing_asset(path)
                if target:
                    if path.startswith("/_next/static/"):
                        cache = "public, max-age=31536000, immutable"
                    else:
                        cache = "public, max-age=3600"
                    try:
                        with open(target, "rb") as handle:
                            self._send(handle.read(), ctype, cache=cache)
                    except OSError:
                        self._send("Topilmadi", status=404)
                    return
            if path.startswith("/api/"):
                query = parse_qs(parsed.query)
                init_data = (query.get("init_data") or [""])[0]
                owner_id = self._owner(init_data)
                if not owner_id:
                    self._json({"error": "Ruxsat yo'q"}, 403)
                    return
                try:
                    if path == "/api/overview":
                        self._json(panel_overview(owner_id))
                    elif path == "/api/leads":
                        self._json(panel_leads(owner_id))
                    elif path == "/api/questions":
                        self._json(panel_questions(owner_id))
                    else:
                        self._json({"error": "Topilmadi"}, 404)
                except Exception as error:
                    print("Panel API xatosi:", error)
                    self._json({"error": "Server xatosi"}, 500)
                return
            self._send("Topilmadi", status=404)

        def _handle_demo(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(min(length, 20000)) or b"{}")
            except Exception:
                self._json({"error": "Noto'g'ri so'rov"}, 400)
                return
            forwarded = self.headers.get("X-Forwarded-For") or ""
            ip = (forwarded.split(",")[0].strip() or self.client_address[0])
            reply, error = demo_reply(
                str(payload.get("niche") or ""),
                payload.get("messages") or [],
                ip,
            )
            if error:
                self._json({"error": error}, 429 if "limit" in error else 400)
            else:
                self._json({"reply": reply})

        def _handle_tts(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(min(length, 4000)) or b"{}")
            except Exception:
                self._json({"error": "Noto'g'ri so'rov"}, 400)
                return
            text = str(payload.get("text") or "").strip()[:900]
            if not text:
                self._json({"error": "Matn bo'sh"}, 400)
                return
            forwarded = self.headers.get("X-Forwarded-For") or ""
            ip = (forwarded.split(",")[0].strip() or self.client_address[0])
            if not demo_quota(ip, "tts"):
                self._json({"error": "Ovoz limiti tugadi"}, 429)
                return
            audio = text_to_speech(
                text,
                voice=str(payload.get("voice") or ""),
                rate=str(payload.get("rate") or ""),
            )
            if not audio:
                self._json({"error": "Ovoz yaratilmadi"}, 500)
                return
            self._send(audio, "audio/mpeg")

        def do_POST(self):
            from urllib.parse import urlparse

            path = urlparse(self.path).path
            if path == "/api/demo":
                self._handle_demo()
                return
            if path == "/api/tts":
                self._handle_tts()
                return
            if path != "/api/answer":
                self._send("Topilmadi", status=404)
                return
            owner_id = self._owner(self.headers.get("X-Init-Data", ""))
            if not owner_id:
                self._json({"error": "Ruxsat yo'q"}, 403)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length) or b"{}")
                ok, message = panel_answer(
                    owner_id,
                    int(payload.get("question_id") or 0),
                    payload.get("text") or ""
                )
            except Exception as error:
                print("Panel javob xatosi:", error)
                self._json({"ok": False, "error": "Server xatosi"}, 500)
                return
            self._json({"ok": ok, "message": message},
                       200 if ok else 400)

        def log_message(self, *args):
            pass

    try:
        server = ThreadingHTTPServer(("0.0.0.0", port), LandingHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print("Landing server:", port)
    except OSError as error:
        print("Landing server ishga tushmadi:", error)


# ==========================================
# 10.1. KUNLIK HISOBOT
# ==========================================

def send_daily_report(owner_id, day):
    rows = get_day_stats(owner_id, day)
    total_messages = sum(row[1] for row in rows)
    total_leads = sum(row[2] for row in rows)
    total_unresolved = sum(row[3] for row in rows)
    label = datetime.strptime(day, "%Y-%m-%d").strftime("%d.%m.%Y")

    if not rows or (total_messages == 0 and total_leads == 0):
        text = (
            f"📊 <b>Kunlik hisobot</b> — {label}\n\n"
            "Bugun botlaringizga yangi xabar kelmadi."
        )
    else:
        parts = [f"📊 <b>Kunlik hisobot</b> — {label}"]
        for _client_id, messages, leads, unresolved, bot_name in rows:
            if messages == 0 and leads == 0 and unresolved == 0:
                continue
            name = html.escape(bot_name or "Bot")
            line = f"{messages} xabar"
            if leads:
                line += f" · <b>{leads} buyurtma</b>"
            if unresolved:
                line += f" · {unresolved} savol sizga uzatildi"
            parts.append(f"🤖 <b>{name}</b>\n{line}")
        parts.append(
            f"Jami: {total_messages} xabar, {total_leads} buyurtma, "
            f"{total_unresolved} uzatilgan savol."
        )
        text = "\n\n".join(parts)

    main_bot.send_message(owner_id, text, parse_mode="HTML")


def daily_report_loop():
    """Har kuni 21:00 (Toshkent) da egalarga kunlik hisobot yuboradi."""
    while True:
        try:
            now = datetime.now(TASHKENT_TZ)
            if now.hour >= REPORT_HOUR:
                day = now.strftime("%Y-%m-%d")
                with db_connect() as db:
                    owners = [
                        row[0] for row in db.execute(
                            "SELECT DISTINCT owner_id FROM clients"
                        ).fetchall()
                    ]
                for owner_id in owners:
                    key = f"report:{owner_id}:{day}"
                    if meta_get(key):
                        continue
                    try:
                        send_daily_report(owner_id, day)
                    except Exception as error:
                        print("Hisobot yuborilmadi:", owner_id, error)
                        continue
                    meta_set(key, "1")
        except Exception as error:
            print("Kunlik hisobot sikli xatosi:", error)
        time.sleep(60)


def trial_reminder_loop():
    """Sinov tugashidan oldin va keyin egalarni ogohlantiradi."""
    while True:
        try:
            with db_connect() as db:
                rows = db.execute(
                    "SELECT owner_id, trial_ends_at FROM owners "
                    "WHERE plan = 'trial'"
                ).fetchall()
            now = utcnow()
            def _trial_reminder(owner_id, trial_ends):
                if owner_id in ADMIN_IDS:
                    return
                until = parse_iso(trial_ends)
                if until is None:
                    return
                seconds_left = (until - now).total_seconds()
                if seconds_left <= 0:
                    key = f"trialover:{owner_id}"
                    if meta_get(key):
                        return
                    text = (
                        "⌛ **Sinov muddati tugadi**\n\n"
                        "Botlaringiz hozir mijozlarga javob bermayapti. "
                        "Tarifni tanlasangiz, bir daqiqada qayta ishlaydi — "
                        "botlar va bilim bazalari joyida.\n\n"
                        "Tariflar: /tarif"
                    )
                    keyboard = types.InlineKeyboardMarkup()
                    keyboard.add(types.InlineKeyboardButton(
                        "💳 Tarifni tanlash", callback_data="show_tarif"
                    ))
                    main_bot.send_message(
                        owner_id, text, parse_mode="Markdown",
                        reply_markup=keyboard
                    )
                    meta_set(key, "1")
                    return
                if seconds_left > 48 * 3600:
                    return
                key = f"trialwarn:{owner_id}"
                if meta_get(key):
                    return
                days_left = int(seconds_left // 86400)
                if seconds_left % 86400:
                    days_left += 1
                date_text = until.astimezone(TASHKENT_TZ).strftime("%d.%m.%Y")
                text = (
                    "⏳ **Sinov muddati tugayapti**\n\n"
                    f"«Altron AI» bepul sinovi {date_text} kuni tugaydi — "
                    f"{days_left} kun qoldi. Sinovdan keyin botlaringiz "
                    "mijozlarga javob bermay qoladi.\n\n"
                    "Tarifni hoziroq tanlasangiz, botlar va bilim bazalari "
                    "saqlanib qoladi."
                )
                keyboard = types.InlineKeyboardMarkup()
                keyboard.add(types.InlineKeyboardButton(
                    "💳 Tarifni tanlash", callback_data="show_tarif"
                ))
                main_bot.send_message(
                    owner_id, text, parse_mode="Markdown",
                    reply_markup=keyboard
                )
                meta_set(key, "1")

            for owner_id, trial_ends in rows:
                if owner_id in ADMIN_IDS:
                    continue
                try:
                    _trial_reminder(owner_id, trial_ends)
                except Exception as error:
                    print("Sinov eslatmasi xatosi:", owner_id, error)
        except Exception as error:
            print("Sinov eslatmasi sikli xatosi:", error)
        time.sleep(600)


# ==========================================
# 11. ISHGA TUSHIRISH
# ==========================================

if __name__ == "__main__":
    init_db()
    restore_bots()
    setup_menu_commands()
    start_landing_server()
    try:
        main_bot.set_chat_menu_button(menu_button=types.MenuButtonWebApp(
            text="📊 Panel",
            web_app=types.WebAppInfo(url=f"{WEBAPP_BASE}/app")
        ))
    except Exception as error:
        print("Menu button qo'yilmadi:", error)
    threading.Thread(target=apply_logo_to_existing, daemon=True).start()
    threading.Thread(target=daily_report_loop, daemon=True).start()
    threading.Thread(target=trial_reminder_loop, daemon=True).start()
    print("DB:", os.path.abspath(DB_NAME), "botlar:", len(get_clients()))
    print(f"LLM: base={BASE_URL or 'openai'} model={MODEL} stt={STT_MODEL if STT_BASE_URL else 'openai'}")
    print("ALTRON AI ISHGA TUSHDI!")
    while True:
        try:
            main_bot.infinity_polling(
                skip_pending=True,
                timeout=30,
                long_polling_timeout=30,
                allowed_updates=["message", "callback_query", "managed_bot"]
            )
            break
        except telebot.apihelper.ApiTelegramException as error:
            # Deploy paytida eski konteyner hali poll qilyapti bo'lishi
            # mumkin — 409 conflict. Crash-loop o'rniga kutib qayta urinamiz.
            if getattr(error, "error_code", None) == 409:
                print("409: eski instance hali ishlayapti, 5 soniyadan "
                      "keyin qayta urinaman")
                time.sleep(5)
                continue
            raise
