import html
import json
import os
import random
import re
import sqlite3
import string
import threading
import time
import unicodedata
from collections import deque
from contextlib import contextmanager
from urllib.parse import quote_plus

import requests
import telebot
from telebot import types
from openai import OpenAI
from cryptography.fernet import Fernet

from templates import TEMPLATES


# ==========================================
# 1. SOZLAMALAR
# ==========================================

BOT_TOKEN = os.getenv("BOT_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
MASTER_KEY = os.getenv("MASTER_KEY")

MODEL = "gpt-4o-mini"
DB_NAME = os.getenv("DB_PATH", "altron.db")

_db_dir = os.path.dirname(DB_NAME)
if _db_dir:
    os.makedirs(_db_dir, exist_ok=True)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_PATH = os.path.join(BASE_DIR, "logo.jpg")

OWNER_MARKER = "[[OWNER]]"
RATE_LIMIT_COUNT = 10
RATE_LIMIT_SECONDS = 60
MAX_QUESTION_LENGTH = 2000
HISTORY_LIMIT = 10
HISTORY_KEEP = 40

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN topilmadi!")

if not MASTER_KEY:
    raise ValueError("MASTER_KEY topilmadi!")

try:
    cipher = Fernet(MASTER_KEY.encode())
except Exception:
    raise ValueError("MASTER_KEY formati noto'g'ri!")

main_bot = telebot.TeleBot(BOT_TOKEN)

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
    if retry:
        text = (
            "Yangi havola tayyor — username yangi, band bo'lmaydi.\n"
            "Pastdagi tugmani bosing."
        )
    else:
        text = (
            "4/4. Pastdagi tugmani bosing — Telegram bot uchun username "
            "va nomni taklif qiladi, siz tasdiqlaysiz.\n\n"
            "Token qo'lda ko'chirish shart emas: tasdiqdan keyin bot "
            "avtomatik qo'shiladi.\n"
            "Bekor qilish uchun /cancel yuboring."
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
        "ask": (
            "Biznesingiz haqida yozing: nima bilan shug'ullanasiz, "
            "ish vaqti, manzil, aloqa, narxlar va tez-tez beriladigan "
            "savollar bilan javoblari."
        ),
        "welcome": (
            "Assalomu alaykum! {name} yordamchisiga xush kelibsiz.\n"
            "Savolingizni yozing, yordam beraman."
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
        "ask": (
            "Bot nima ish bajarishi kerak?\n"
            "Biznesingiz va xizmatlaringiz haqida yozing."
        ),
        "welcome": (
            "Assalomu alaykum! {name} botiga xush kelibsiz.\n"
            "Savolingizni yozishingiz mumkin."
        ),
        "prompt": (
            "Siz {name} nomli biznes yordamchisisiz.\n"
            "Biznes haqida ma'lumot: {description}\n"
        ),
        "notify": True,
        "tokens": 700,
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
        columns = [
            row[1] for row in db.execute("PRAGMA table_info(clients)")
        ]
        if "bot_type" not in columns:
            db.execute(
                "ALTER TABLE clients "
                "ADD COLUMN bot_type TEXT DEFAULT 'custom'"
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
            "SELECT id, bot_name, bot_type FROM clients WHERE owner_id = ?",
            (owner_id,)
        ).fetchall()


@contextmanager
def db_session():
    db = db_connect()
    try:
        yield db
        db.commit()
    finally:
        db.close()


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
        else:
            api_key = OPENAI_API_KEY

        if not api_key:
            print("API kalit topilmadi:", client_id)
            return

        customer_bot = telebot.TeleBot(token)
        ai = OpenAI(api_key=api_key)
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

        @customer_bot.message_handler(commands=["start"])
        def welcome(message):
            customer_bot.reply_to(
                message, bot_type["welcome"].format(name=bot_name)
            )

        @customer_bot.message_handler(commands=["reset"])
        def reset_history(message):
            clear_history(client_id, message.chat.id)
            customer_bot.reply_to(message, "Suhbat tarixi tozalandi.")

        @customer_bot.message_handler(content_types=["text"])
        def answer(message):
            chat_id = message.chat.id
            question = (message.text or "").strip()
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
            try:
                history = load_history(client_id, chat_id)
                history.append({"role": "user", "content": question})
                response = ai.chat.completions.create(
                    model=MODEL,
                    messages=[system_message, *history],
                    max_tokens=bot_type["tokens"]
                )
                result = response.choices[0].message.content or ""
                needs_owner = OWNER_MARKER in result
                result = result.replace(OWNER_MARKER, "").strip()
                if not result:
                    result = "Javob tayyorlashda xatolik yuz berdi."
                save_message(client_id, chat_id, "user", question)
                save_message(client_id, chat_id, "assistant", result)
                customer_bot.reply_to(message, result)
                if needs_owner and notify_enabled:
                    notify_owner(message, question, result)
            except Exception as error:
                print("AI xatolik:", client_id, error)
                customer_bot.reply_to(
                    message,
                    "Texnik xatolik yuz berdi. Keyinroq urinib ko'ring."
                )

        print("Mijoz boti ishga tushdi:", bot_name, f"({type_key})")
        customer_bot.infinity_polling(
            skip_pending=True, timeout=30, long_polling_timeout=30
        )
    except Exception as error:
        print("Bot ishga tushirish xatosi:", client_id, error)
    finally:
        with bots_lock:
            running_bots.discard(client_id)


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
    for client in get_clients():
        start_customer_bot(client)


# ==========================================
# 4.1. MIJOZ BOTIGA ALTRON LOGOSI VA TAVSIFI
# ==========================================

def set_default_logo(token):
    """
    Har bir yangi mijoz botiga Altron logotipi va mualliflik tavsifini
    o'rnatadi. logo.jpg fayli bot_v5.py bilan bir papkada bo'lishi kerak.
    """
    logo_ok = False

    if os.path.exists(LOGO_PATH):
        try:
            with open(LOGO_PATH, "rb") as logo_file:
                response = requests.post(
                    f"https://api.telegram.org/bot{token}/setMyProfilePhoto",
                    data={
                        "photo": json.dumps({
                            "type": "static",
                            "photo": "attach://logo"
                        })
                    },
                    files={"logo": ("logo.jpg", logo_file, "image/jpeg")},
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
            types.BotCommand("start", "Tizimni ishga tushirish"),
            types.BotCommand("newbot", "Yangi AI-bot yaratish"),
            types.BotCommand("mybots", "Mening botlarim"),
            types.BotCommand("cancel", "Jarayonni bekor qilish"),
            types.BotCommand("help", "Yordam"),
        ])
    except Exception as error:
        print("Menyu o'rnatishda xatolik:", error)


def main_keyboard():
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton(
        "🤖 O'z botimni yaratish", callback_data="create_bot"
    ))
    keyboard.add(types.InlineKeyboardButton(
        "📋 Mening botlarim", callback_data="my_bots"
    ))
    return keyboard


def type_keyboard():
    keyboard = types.InlineKeyboardMarkup()
    for key, item in BOT_TYPES.items():
        keyboard.add(types.InlineKeyboardButton(
            item["title"], callback_data=f"type_{key}"
        ))
    return keyboard


def template_keyboard():
    keyboard = types.InlineKeyboardMarkup()
    for key, item in TEMPLATES.items():
        keyboard.add(types.InlineKeyboardButton(
            item["title"], callback_data=f"tpl_{key}"
        ))
    keyboard.add(types.InlineKeyboardButton(
        "✍️ O'zim yozaman", callback_data="tpl_empty"
    ))
    return keyboard


def begin_creation(chat_id, user_id):
    user_states[user_id] = {"step": "type", "owner_id": user_id}
    main_bot.send_message(
        chat_id,
        "1/4. Qanday bot yaratmoqchisiz? Turini tanlang:\n\n"
        "Bekor qilish uchun /cancel yuboring.",
        reply_markup=type_keyboard()
    )


def show_my_bots(chat_id, user_id):
    clients = get_user_clients(user_id)
    if not clients:
        main_bot.send_message(
            chat_id,
            "Sizda hali yaratilgan botlar yo'q.\n"
            "Yangi bot yaratish uchun /newbot yuboring."
        )
        return
    result = "Sizning botlaringiz:\n\n"
    for number, client in enumerate(clients, start=1):
        type_title = get_type(client[2])["title"]
        result += f"{number}. {client[1]}\n    {type_title}\n\n"
    result += "Yangi bot qo'shish uchun /newbot yuboring."
    main_bot.send_message(chat_id, result)


# ==========================================
# 6. ASOSIY ALTRON BOTI
# ==========================================

@main_bot.message_handler(commands=["start"])
def start(message):
    user_states.pop(message.from_user.id, None)
    main_bot.send_message(
        message.chat.id,
        "Assalomu alaykum!\n"
        "ALTRON AI platformasiga xush kelibsiz.\n\n"
        "Bu yerda o'zingiz uchun Telegram bot yaratishingiz mumkin.",
        reply_markup=main_keyboard()
    )


@main_bot.message_handler(commands=["help"])
def help_command(message):
    main_bot.send_message(
        message.chat.id,
        "Buyruqlar:\n\n"
        "/start - Tizimni ishga tushirish\n"
        "/newbot - Yangi AI-bot yaratish\n"
        "/mybots - Mening botlarim\n"
        "/cancel - Jarayonni bekor qilish",
        reply_markup=main_keyboard()
    )


@main_bot.message_handler(commands=["newbot"])
def newbot_command(message):
    begin_creation(message.chat.id, message.from_user.id)


@main_bot.message_handler(commands=["mybots"])
def mybots_command(message):
    show_my_bots(message.chat.id, message.from_user.id)


@main_bot.message_handler(commands=["cancel"])
def cancel(message):
    had_state = user_states.pop(message.from_user.id, None)
    if had_state:
        main_bot.reply_to(message, "Jarayon bekor qilindi.")
    else:
        main_bot.reply_to(message, "Bekor qilinadigan jarayon yo'q.")


@main_bot.callback_query_handler(func=lambda call: call.data == "create_bot")
def create_bot(call):
    main_bot.answer_callback_query(call.id)
    begin_creation(call.message.chat.id, call.from_user.id)


@main_bot.callback_query_handler(func=lambda call: call.data == "my_bots")
def my_bots(call):
    main_bot.answer_callback_query(call.id)
    show_my_bots(call.message.chat.id, call.from_user.id)


@main_bot.callback_query_handler(
    func=lambda call: call.data.startswith("type_")
)
def choose_type(call):
    user_id = call.from_user.id
    state = user_states.get(user_id)
    main_bot.answer_callback_query(call.id)
    if not state or state.get("step") != "type":
        return
    type_key = call.data[len("type_"):]
    if type_key not in BOT_TYPES:
        return
    state["bot_type"] = type_key
    state["step"] = "name"
    main_bot.send_message(
        call.message.chat.id,
        f"Tanlandi: {BOT_TYPES[type_key]['title']}\n\n"
        "2/4. Yangi botingiz nomini yozing:"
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
        main_bot.send_message(chat_id, "3/4. " + type_info["ask"])
        return
    item = TEMPLATES.get(key)
    if not item:
        return
    template_text = item["text"][:3000]
    state["description"] = template_text
    state["step"] = "description_confirm"
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(types.InlineKeyboardButton(
        "✅ Shunday qoldirish", callback_data="desc_ok"
    ))
    keyboard.add(types.InlineKeyboardButton(
        "✏️ O'zim yozaman", callback_data="desc_edit"
    ))
    main_bot.send_message(
        chat_id,
        "Mana tayyor matn. Kvadrat qavs ichidagi joylarni o'zingiznikiga "
        "almashtirsangiz yaxshi bo'ladi — bot ularni o'zidan to'qib "
        "chiqarmaydi.\n\n" + template_text,
        reply_markup=keyboard
    )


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
        state["step"] = "description"
        type_info = get_type(state.get("bot_type"))
        main_bot.send_message(chat_id, "3/4. " + type_info["ask"])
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
        state["step"] = "template"
        main_bot.reply_to(
            message,
            "3/4. Biznesingiz qaysi turga yaqin? Kategoriyani tanlang — "
            "tayyor matn beraman, faqat o'zingiznikini almashtirasiz.\n\n"
            "Xohlasangiz to'g'ridan-to'g'ri o'z tavsifingizni yozishingiz "
            "ham mumkin.",
            reply_markup=template_keyboard()
        )
    elif step in ("template", "description", "description_confirm"):
        state["description"] = value[:3000]
        send_create_link(message.chat.id, user_id, reply_message=message)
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
            test_ai = OpenAI(api_key=value)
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

def finish_creation(user_id):
    state = user_states.get(user_id)
    if not state:
        return
    try:
        client_id = save_client(state)
        client = next(
            item for item in get_clients() if item[0] == client_id
        )
        start_customer_bot(client)

        # Logotip va tavsifni bot yaratilishi bilan birga o'rnatamiz.
        threading.Thread(
            target=set_default_logo,
            args=(state["token"],),
            daemon=True
        ).start()

        remove_create_button(user_id, state.get("create_message_id"))
        user_states.pop(user_id, None)
        type_title = get_type(state.get("bot_type"))["title"]
        main_bot.send_message(
            user_id,
            "✅ Bot ma'lumotlari saqlandi!\n\n"
            f"Bot nomi: {client[2]}\n"
            f"Turi: {type_title}\n"
            "Bot ishga tushirilmoqda.\n\n"
            "Yangi botingizga kirib /start yuboring.\n"
            "Botlaringiz ro'yxati: /mybots"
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
# 10. ISHGA TUSHIRISH
# ==========================================

if __name__ == "__main__":
    init_db()
    restore_bots()
    setup_menu_commands()
    print("ALTRON AI ISHGA TUSHDI!")
    main_bot.infinity_polling(
        skip_pending=True,
        timeout=30,
        long_polling_timeout=30,
        allowed_updates=["message", "callback_query", "managed_bot"]
    )
