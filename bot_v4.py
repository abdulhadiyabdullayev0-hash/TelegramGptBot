import html
import json
import os
import sqlite3
import threading
import time
from collections import deque
from contextlib import contextmanager

import requests
import telebot
from telebot import types
from openai import OpenAI
from cryptography.fernet import Fernet


# ==========================================
# 1. SOZLAMALAR
# ==========================================

BOT_TOKEN = os.getenv("BOT_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
MASTER_KEY = os.getenv("MASTER_KEY")

MODEL = "gpt-4o-mini"
# Railway'da baza Volume ichida saqlanishi uchun DB_PATH o'zgaruvchisidan
# foydalaniladi (masalan: /data/altron.db). Berilmasa, oddiy papkada turadi.
DB_NAME = os.getenv("DB_PATH", "altron.db")

_db_dir = os.path.dirname(DB_NAME)
if _db_dir:
    os.makedirs(_db_dir, exist_ok=True)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_PATH = os.path.join(BASE_DIR, "logo.jpg")

# Mijoz botlari uchun qoidalar
OWNER_MARKER = "[[OWNER]]"      # AI shu belgini yozsa, egasiga xabar ketadi
RATE_LIMIT_COUNT = 10           # bir mijoz ...
RATE_LIMIT_SECONDS = 60         # ... shuncha soniyada ko'pi bilan 10 xabar
MAX_QUESTION_LENGTH = 2000      # bitta xabar uzunligi (belgi)
HISTORY_LIMIT = 10              # AI ga yuboriladigan oxirgi xabarlar soni
HISTORY_KEEP = 40               # bazada har suhbat uchun saqlanadigan xabarlar

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN topilmadi!")

if not MASTER_KEY:
    raise ValueError("MASTER_KEY topilmadi!")

try:
    cipher = Fernet(MASTER_KEY.encode())
except Exception:
    raise ValueError("MASTER_KEY formati noto'g'ri!")

main_bot = telebot.TeleBot(BOT_TOKEN)

user_states = {}
running_bots = set()
bots_lock = threading.Lock()


# ==========================================
# 2. BOT TURLARI
# ==========================================
# Yangi tur qo'shish uchun shu lug'atga yangi kalit qo'shish kifoya.
#   title   - tugmada ko'rinadigan nom
#   ask     - tavsif bosqichida foydalanuvchidan nima so'raladi
#   welcome - mijoz botining /start javobi ({name} o'rniga bot nomi qo'yiladi)
#   prompt  - AI uchun asosiy ko'rsatma ({name}, {description} to'ldiriladi)
#   tokens  - javob uzunligi limiti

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
    "content": {
        "title": "✍️ Kontent yordamchisi",
        "ask": (
            "Biznesingiz, mahsulot/xizmatlaringiz, auditoriyangiz va "
            "yozuv uslubingiz (rasmiy, do'stona, hazilomuz) haqida yozing."
        ),
        "welcome": (
            "Assalomu alaykum! {name} kontent yordamchisiga xush kelibsiz.\n"
            "Qanday post, reklama yoki matn kerakligini yozing."
        ),
        "prompt": (
            "Siz {name} uchun professional kontent yordamchisisiz: "
            "ijtimoiy tarmoq postlari, reklama matnlari, sarlavhalar va "
            "xabarlar yozasiz.\n"
            "Biznes va uslub haqida ma'lumot:\n"
            "{description}\n\n"
            "Matnni shu biznes uslubida yozing. Kerak bo'lsa, 2-3 "
            "variant taklif qiling. Faktlarni (narx, aksiya, manzil) "
            "o'ylab topmang, foydalanuvchi bermagan bo'lsa, so'rang.\n"
        ),
        "tokens": 900,
    },
    "translator": {
        "title": "🌐 Tarjimon",
        "ask": (
            "Qaysi tillar o'rtasida tarjima qilsin? (masalan: o'zbek, "
            "ingliz, rus). Kerak bo'lsa, uslub haqida ham yozing "
            "(rasmiy, oddiy, biznes)."
        ),
        "welcome": (
            "Assalomu alaykum! {name} tarjimon botiga xush kelibsiz.\n"
            "Tarjima qilinadigan matnni yuboring."
        ),
        "prompt": (
            "Siz {name} nomli professional tarjimonsiz.\n"
            "Tillar va talablar:\n"
            "{description}\n\n"
            "Foydalanuvchi matn yuborsa, uni belgilangan tillardan "
            "tegishlisiga tarjima qiling. Matn tilini o'zingiz aniqlang. "
            "Faqat tarjimani yozing, ortiqcha izoh qo'shmang. "
            "Ma'nosi ikki xil bo'lishi mumkin bo'lgan joyda qisqa "
            "izoh bering.\n"
        ),
        "tokens": 900,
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


def build_system_prompt(type_key, bot_name, description):
    bot_type = get_type(type_key)

    text = bot_type["prompt"].format(
        name=bot_name,
        description=description
    )

    text += COMMON_RULES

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

        # Suhbat tarixi jadvali (matn shifrlangan holda saqlanadi)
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

        # Eski bazani buzmasdan yangi ustun qo'shamiz (migratsiya).
        # Eski botlar avtomatik "custom" turi bo'lib qoladi.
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
    # Ustunlar tartibi: 0 id, 1 owner_id, 2 bot_name, 3 description,
    # 4 token_enc, 5 api_mode, 6 api_key_enc, 7 bot_type
    with db_connect() as db:
        return db.execute(
            "SELECT * FROM clients"
        ).fetchall()


def get_user_clients(owner_id):
    with db_connect() as db:
        return db.execute(
            "SELECT id, bot_name, bot_type FROM clients "
            "WHERE owner_id = ?",
            (owner_id,)
        ).fetchall()


@contextmanager
def db_session():
    """Ulanishni ishlatib bo'lgach yopadi (yangi funksiyalar uchun)."""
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
            # Eski xabarlarni tozalab turamiz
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
                history.append({
                    "role": role,
                    "content": decrypt(content)
                })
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
            "content": build_system_prompt(
                type_key, bot_name, description
            )
        }

        # --- Spamdan himoya ---
        recent = {}
        warned = {}
        recent_lock = threading.Lock()

        def check_rate(chat_id):
            """'ok' | 'warn' (birinchi marta) | 'silent' qaytaradi."""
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

        # --- Egasiga xabar yuborish ---
        def notify_owner(message, question, reply_text):
            try:
                user = message.from_user
                full_name = " ".join(
                    part for part in [user.first_name, user.last_name]
                    if part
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

                main_bot.send_message(
                    owner_id,
                    text,
                    parse_mode="HTML"
                )

            except Exception as error:
                print("Egasiga xabar yuborib bo'lmadi:", client_id, error)

        @customer_bot.message_handler(commands=["start"])
        def welcome(message):
            customer_bot.reply_to(
                message,
                bot_type["welcome"].format(name=bot_name)
            )

        @customer_bot.message_handler(commands=["reset"])
        def reset_history(message):
            clear_history(client_id, message.chat.id)
            customer_bot.reply_to(
                message,
                "Suhbat tarixi tozalandi."
            )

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
                history.append({
                    "role": "user",
                    "content": question
                })

                response = ai.chat.completions.create(
                    model=MODEL,
                    messages=[
                        system_message,
                        *history
                    ],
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
            skip_pending=True,
            timeout=30,
            long_polling_timeout=30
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
        target=customer_bot_worker,
        args=(data,),
        daemon=True
    )
    thread.start()


def restore_bots():
    for client in get_clients():
        start_customer_bot(client)


# ==========================================
# 4.1. MIJOZ BOTIGA ALTRON LOGOSINI QO'YISH
# ==========================================

def set_default_logo(token):
    """
    Mijoz botida profil rasmi bo'lmasa, Altron logosini qo'yadi.
    Mijozning o'z rasmi bor bo'lsa, tegmaydi.
    Xato bo'lsa ham bot yaratish jarayoniga ta'sir qilmaydi.
    """
    if not os.path.exists(LOGO_PATH):
        print("logo.jpg topilmadi, profil rasmi qo'yilmadi")
        return False

    try:
        api = telebot.TeleBot(token)
        me = api.get_me()

        try:
            photos = api.get_user_profile_photos(me.id, limit=1)
            if photos.total_count > 0:
                return False
        except Exception:
            pass

        with open(LOGO_PATH, "rb") as logo_file:
            response = requests.post(
                f"https://api.telegram.org/bot{token}/setMyProfilePhoto",
                data={
                    "photo": json.dumps({
                        "type": "static",
                        "photo": "attach://logo"
                    })
                },
                files={"logo": logo_file},
                timeout=30
            )

        result = response.json()

        if not result.get("ok"):
            print("Logo qo'yilmadi:", result.get("description"))
            return False

        return True

    except Exception as error:
        print("Logo qo'yishda xatolik:", error)
        return False


# ==========================================
# 5. YORDAMCHI FUNKSIYALAR (menyu, yaratish, ro'yxat)
# ==========================================

def setup_menu_commands():
    """Telegram menyusidagi buyruqlar ro'yxatini o'rnatadi."""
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

    keyboard.add(
        types.InlineKeyboardButton(
            "🤖 O'z botimni yaratish",
            callback_data="create_bot"
        )
    )

    keyboard.add(
        types.InlineKeyboardButton(
            "📋 Mening botlarim",
            callback_data="my_bots"
        )
    )

    return keyboard


def type_keyboard():
    keyboard = types.InlineKeyboardMarkup()

    for key, item in BOT_TYPES.items():
        keyboard.add(
            types.InlineKeyboardButton(
                item["title"],
                callback_data=f"type_{key}"
            )
        )

    return keyboard


def begin_creation(chat_id, user_id):
    """Yangi bot yaratish jarayonini boshlaydi (eski jarayon tozalanadi)."""
    user_states[user_id] = {
        "step": "type",
        "owner_id": user_id
    }

    main_bot.send_message(
        chat_id,
        "1/5. Qanday bot yaratmoqchisiz? Turini tanlang:\n\n"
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
# 6. ASOSIY ALTRON BOTI (buyruqlar va tugmalar)
# ==========================================

@main_bot.message_handler(commands=["start"])
def start(message):
    # /start jarayonni tozalaydi (yarim qolgan jarayon tiqilib qolmasin)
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


@main_bot.callback_query_handler(
    func=lambda call: call.data == "create_bot"
)
def create_bot(call):
    main_bot.answer_callback_query(call.id)
    begin_creation(call.message.chat.id, call.from_user.id)


@main_bot.callback_query_handler(
    func=lambda call: call.data == "my_bots"
)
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
        "2/5. Yangi botingiz nomini yozing:"
    )


# ==========================================
# 7. MIJOZ BOT YARATISH JARAYONI
# ==========================================

@main_bot.message_handler(content_types=["text"])
def process_message(message):
    user_id = message.from_user.id
    state = user_states.get(user_id)
    value = (message.text or "").strip()

    # Noma'lum buyruq tokenga o'xshab tekshirilib ketmasin
    if value.startswith("/"):
        main_bot.reply_to(
            message,
            "Noma'lum buyruq. Buyruqlar ro'yxati uchun /help yuboring."
        )
        return

    if not state:
        main_bot.reply_to(
            message,
            "Boshlash uchun /start yuboring."
        )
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
        state["step"] = "description"

        type_info = get_type(state.get("bot_type"))

        main_bot.reply_to(
            message,
            "3/5. " + type_info["ask"]
        )

    elif step == "description":
        state["description"] = value[:3000]
        state["step"] = "token"

        main_bot.reply_to(
            message,
            "4/5. BotFather orqali yaratgan bot tokeningizni yuboring.\n\n"
            "Token maxfiy saqlanadi. Uni boshqa hech kimga yubormang.\n"
            "Bekor qilish uchun /cancel yuboring."
        )

    elif step == "token":
        try:
            # Tokenga tasodifan tushib qolgan bo'shliqlarni olib tashlaymiz
            token_value = value.replace(" ", "").replace("\n", "")

            test_bot = telebot.TeleBot(token_value)
            bot_info = test_bot.get_me()

            if not bot_info:
                raise ValueError("Token tekshirilmadi")

            state["token"] = token_value
            state["step"] = "api_mode"

            keyboard = types.InlineKeyboardMarkup()

            keyboard.add(
                types.InlineKeyboardButton(
                    "O'z API kalitim",
                    callback_data="api_own"
                )
            )

            keyboard.add(
                types.InlineKeyboardButton(
                    "Altron API xizmati",
                    callback_data="api_shared"
                )
            )

            main_bot.reply_to(
                message,
                f"Token tasdiqlandi: @{bot_info.username}\n\n"
                "5/5. OpenAI xizmatini tanlang:",
                reply_markup=keyboard
            )

        except Exception as error:
            print("Token tekshirish xatosi:", error)
            main_bot.reply_to(
                message,
                "Token noto'g'ri yoki ishlamayapti. Qayta tekshiring.\n"
                "Bekor qilish uchun /cancel yuboring."
            )

        finally:
            try:
                main_bot.delete_message(
                    message.chat.id,
                    message.message_id
                )
            except Exception:
                pass

    elif step == "api_mode":
        main_bot.reply_to(
            message,
            "Iltimos, yuqoridagi tugmalardan birini tanlang."
        )

    elif step == "api_key":
        try:
            main_bot.delete_message(
                message.chat.id,
                message.message_id
            )
        except Exception:
            pass

        try:
            test_ai = OpenAI(api_key=value)

            test_ai.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "user", "content": "Reply OK"}
                ],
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
# 8. API XIZMATINI TANLASH
# ==========================================

@main_bot.callback_query_handler(
    func=lambda call: call.data in ["api_own", "api_shared"]
)
def choose_api(call):
    user_id = call.from_user.id
    state = user_states.get(user_id)

    main_bot.answer_callback_query(call.id)

    if not state or state.get("step") != "api_mode":
        return

    if call.data == "api_own":
        state["step"] = "api_key"

        main_bot.send_message(
            user_id,
            "OpenAI API kalitingizni yuboring.\n"
            "Xabar tekshirilgach o'chiriladi."
        )

    else:
        if not OPENAI_API_KEY:
            main_bot.send_message(
                user_id,
                "Altron API xizmati hozir sozlanmagan."
            )
            return

        state["api_mode"] = "shared"
        state["api_key"] = None

        finish_creation(user_id)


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
            item for item in get_clients()
            if item[0] == client_id
        )

        start_customer_bot(client)

        threading.Thread(
            target=set_default_logo,
            args=(state["token"],),
            daemon=True
        ).start()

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
            user_id,
            "Botni yaratishda xatolik yuz berdi."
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
        long_polling_timeout=30
    )
