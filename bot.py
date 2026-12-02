
import os
import sqlite3
import threading
import hashlib

import telebot
from telebot import types
from openai import OpenAI
from cryptography.fernet import Fernet


# ==================================================
# 1. ASOSIY SOZLAMALAR
# ==================================================

MAIN_BOT_TOKEN = os.getenv("TELEGRAM_TOKEN")
SHARED_OPENAI_KEY = os.getenv("OPENAI_API_KEY")
MASTER_KEY = os.getenv("MASTER_KEY")

MODEL = "gpt-4o-mini"
DB_NAME = "altron.db"

if not MAIN_BOT_TOKEN:
    raise ValueError("TELEGRAM_TOKEN sozlanmagan!")

if not MASTER_KEY:
    raise ValueError("MASTER_KEY sozlanmagan!")

try:
    cipher = Fernet(MASTER_KEY.encode())
except Exception:
    raise ValueError("MASTER_KEY noto'g'ri!")

main_bot = telebot.TeleBot(MAIN_BOT_TOKEN)

# Mijozlar jarayoni
user_states = {}

# Ishlayotgan botlar
running_bots = set()
bots_lock = threading.Lock()


# ==================================================
# 2. MA'LUMOTLAR BAZASI
# ==================================================

def init_db():
    with sqlite3.connect(DB_NAME) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS clients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER,
                bot_name TEXT,
                description TEXT,
                token_enc TEXT,
                api_mode TEXT,
                api_key_enc TEXT
            )
        """)
        db.commit()


def encrypt(value):
    return cipher.encrypt(value.encode()).decode()


def decrypt(value):
    return cipher.decrypt(value.encode()).decode()


def save_client(data):
    with sqlite3.connect(DB_NAME) as db:
        cursor = db.execute("""
            INSERT INTO clients (
                owner_id, bot_name, description,
                token_enc, api_mode, api_key_enc
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            data["owner_id"],
            data["bot_name"],
            data["description"],
            encrypt(data["token"]),
            data["api_mode"],
            encrypt(data["api_key"]) if data.get("api_key") else None
        ))

        db.commit()
        return cursor.lastrowid


def get_clients():
    with sqlite3.connect(DB_NAME) as db:
        return db.execute(
            "SELECT * FROM clients"
        ).fetchall()


# ==================================================
# 3. MIJOZ BOTINI ISHGA TUSHIRISH
# ==================================================

def start_customer_bot(client_data):

    client_id = client_data[0]

    with bots_lock:
        if client_id in running_bots:
            return

        running_bots.add(client_id)

    thread = threading.Thread(
        target=customer_bot_worker,
        args=(client_data,),
        daemon=True
    )

    thread.start()


def customer_bot_worker(data):

    client_id = data[0]
    bot_name = data[2]
    description = data[3]
    token = decrypt(data[4])
    api_mode = data[5]

    if api_mode == "own":
        api_key = decrypt(data[6])
    else:
        api_key = SHARED_OPENAI_KEY

    if not api_key:
        print("API kalit topilmadi:", client_id)
        return

    customer_bot = telebot.TeleBot(token)
    ai = OpenAI(api_key=api_key)

    histories = {}

    @customer_bot.message_handler(commands=["start"])
    def welcome(message):
        customer_bot.reply_to(
            message,
            f"Assalomu alaykum! {bot_name} botiga xush kelibsiz.\n"
            "Savolingizni yozishingiz mumkin."
        )

    @customer_bot.message_handler(content_types=["text"])
    def answer(message):

        chat_id = message.chat.id

        if chat_id not in histories:
            histories[chat_id] = []

        histories[chat_id].append({
            "role": "user",
            "content": message.text
        })

        try:
            response = ai.chat.completions.create(
                model=MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            f"Siz {bot_name} nomli biznes yordamchisisiz.\n"
                            f"Biznes haqida ma'lumot: {description}\n"
                            "Foydalanuvchiga u yozgan tilda javob bering. "
                            "Aniq, odobli va foydali bo'ling. "
                            "Bilmagan ma'lumotni o'ylab topmang."
                        )
                    },
                    *histories[chat_id][-10:]
                ]
            )

            result = response.choices[0].message.content

            if not result:
                result = "Javob tayyorlashda xatolik yuz berdi."

            histories[chat_id].append({
                "role": "assistant",
                "content": result
            })

            customer_bot.reply_to(message, result)

        except Exception as error:
            print("AI xatolik:", error)
            customer_bot.reply_to(
                message,
                "Texnik xatolik yuz berdi. Keyinroq urinib ko'ring."
            )

    print(f"Mijoz boti ishga tushdi: {bot_name}")

    try:
        customer_bot.infinity_polling(
            skip_pending=True,
            timeout=30,
            long_polling_timeout=30
        )
    except Exception as error:
        print(f"Bot {client_id} xatoligi:", error)
    finally:
        with bots_lock:
            running_bots.discard(client_id)


# ==================================================
# 4. MIJOZLAR RO'YXATINI QAYTA ISHGA TUSHIRISH
# ==================================================

def restore_bots():
    for client in get_clients():
        start_customer_bot(client)


# ==================================================
# 5. ASOSIY BOT MENYUSI
# ==================================================

@main_bot.message_handler(commands=["start"])
def start(message):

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

    main_bot.send_message(
        message.chat.id,
        "Assalomu alaykum! Altron AI platformasiga xush kelibsiz.\n\n"
        "Bu yerda o'zingiz uchun Telegram bot yaratishingiz mumkin.",
        reply_markup=keyboard
    )


# ==================================================
# 6. BOT YARATISH JARAYONI
# ==================================================

@main_bot.callback_query_handler(
    func=lambda call: call.data == "create_bot"
)
def create_bot(call):

    user_states[call.from_user.id] = {
        "step": "name",
        "owner_id": call.from_user.id
    }

    main_bot.answer_callback_query(call.id)

    main_bot.send_message(
        call.message.chat.id,
        "1/4. Yangi botingiz nomini yozing:"
    )


# ==================================================
# 7. MIJOZ BOTLARINI KO'RISH
# ==================================================

@main_bot.callback_query_handler(
    func=lambda call: call.data == "my_bots"
)
def my_bots(call):

    main_bot.answer_callback_query(call.id)

    clients = [
        c for c in get_clients()
        if c[1] == call.from_user.id
    ]

    if not clients:
        main_bot.send_message(
            call.message.chat.id,
            "Sizda hali yaratilgan botlar yo'q."
        )
        return

    result = "Sizning botlaringiz:\n\n"

    for client in clients:
        result += f"🤖 {client[2]}\n"

    main_bot.send_message(
        call.message.chat.id,
        result
    )


# ==================================================
# 8. MIJOZ XABARLARINI QABUL QILISH
# ==================================================

@main_bot.message_handler(content_types=["text"])
def process_message(message):

    user_id = message.from_user.id
    state = user_states.get(user_id)

    if not state:
        main_bot.reply_to(
            message,
            "Boshlash uchun /start buyrug'ini yuboring."
        )
        return

    step = state["step"]
    value = message.text.strip()

    if step == "name":

        state["bot_name"] = value
        state["step"] = "description"

        main_bot.reply_to(
            message,
            "2/4. Bot nima ish bajarishi kerak?\n"
            "Biznesingiz va xizmatlaringiz haqida yozing."
        )

    elif step == "description":

        state["description"] = value
        state["step"] = "token"

        main_bot.reply_to(
            message,
            "3/4. BotFather orqali yaratgan Telegram bot "
            "tokeningizni yuboring.\n\n"
            "Tokenni hech kimga oshkor qilmang."
        )

    elif step == "token":

        try:
            test_bot = telebot.TeleBot(value)
            bot_info = test_bot.get_me()

            if not bot_info:
                raise ValueError("Token tekshirilmadi")

            state["token"] = value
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
                "4/4. OpenAI xizmatini tanlang:",
                reply_markup=keyboard
            )

        except Exception:
            main_bot.reply_to(
                message,
                "Token noto'g'ri yoki ishlamayapti. "
                "BotFather'dan tekshirib qayta yuboring."
            )

        finally:
            try:
                main_bot.delete_message(
                    message.chat.id,
                    message.message_id
                )
            except Exception:
                pass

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
            print("API tekshirish xatosi:", error)

            main_bot.send_message(
                user_id,
                "API kalit ishlamadi. Kalitni tekshirib qayta yuboring."
            )


# ==================================================
# 9. API TANLOVI
# ==================================================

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
            "Kalit maxfiy shifrlangan holda saqlanadi."
        )

    else:

        if not SHARED_OPENAI_KEY:
            main_bot.send_message(
                user_id,
                "Altron API xizmati hozir sozlanmagan. "
                "Boshqa variantni tanlang."
            )
            return

        state["api_mode"] = "shared"
        state["api_key"] = None

        finish_creation(user_id)


# ==================================================
# 10. BOTNI YARATISH VA ISHGA TUSHIRISH
# ==================================================

def finish_creation(user_id):

    state = user_states.get(user_id)

    if not state:
        return

    try:
        client_id = save_client(state)

        client = next(
            c for c in get_clients()
            if c[0] == client_id
        )

        start_customer_bot(client)

        del user_states[user_id]

        main_bot.send_message(
            user_id,
            "✅ Buyurtmangiz bajarildi!\n\n"
            f"Bot nomi: {client[2]}\n"
            "Bot ishga tushirilmoqda.\n\n"
            "Endi o'z botingizga kirib /start yuboring."
        )

    except Exception as error:
        print("Yaratish xatosi:", error)

        main_bot.send_message(
            user_id,
            "Botni yaratishda xatolik yuz berdi. "
            "Keyinroq qayta urinib ko'ring."
        )


# ==================================================
# 11. ISHGA TUSHIRISH
# ==================================================

if __name__ == "__main__":

    init_db()
    restore_bots()

    print("ALTRON AI ISHGA TUSHDI!")

    main_bot.infinity_polling(
        skip_pending=True,
        timeout=30,
        long_polling_timeout=30
    )

