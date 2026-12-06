
import os
import sqlite3
import threading
import time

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
DB_NAME = "altron.db"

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
# 2. MA'LUMOTLAR BAZASI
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
    with db_connect() as db:
        return db.execute(
            "SELECT * FROM clients"
        ).fetchall()


def get_user_clients(owner_id):
    with db_connect() as db:
        return db.execute(
            "SELECT id, bot_name FROM clients WHERE owner_id = ?",
            (owner_id,)
        ).fetchall()


# ==========================================
# 3. MIJOZ BOTINI ISHGA TUSHIRISH
# ==========================================

def customer_bot_worker(data):
    client_id = data[0]

    try:
        bot_name = data[2]
        description = data[3]
        token = decrypt(data[4])
        api_mode = data[5]

        if api_mode == "own":
            api_key = decrypt(data[6])
        else:
            api_key = OPENAI_API_KEY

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

        @customer_bot.message_handler(commands=["reset"])
        def reset_history(message):
            histories.pop(message.chat.id, None)
            customer_bot.reply_to(
                message,
                "Suhbat tarixi tozalandi."
            )

        @customer_bot.message_handler(content_types=["text"])
        def answer(message):
            chat_id = message.chat.id
            question = message.text.strip()

            if not question:
                return

            history = histories.setdefault(chat_id, [])
            history.append({
                "role": "user",
                "content": question
            })

            system_message = {
                "role": "system",
                "content": (
                    f"Siz {bot_name} nomli biznes yordamchisisiz.\n"
                    f"Biznes haqida ma'lumot: {description}\n"
                    "Foydalanuvchiga u yozgan tilda javob bering. "
                    "Aniq, odobli va foydali bo'ling. "
                    "Bilmagan ma'lumotni o'ylab topmang."
                )
            }

            try:
                response = ai.chat.completions.create(
                    model=MODEL,
                    messages=[
                        system_message,
                        *history[-10:]
                    ],
                    max_tokens=700
                )

                result = response.choices[0].message.content

                if not result:
                    result = "Javob tayyorlashda xatolik yuz berdi."

                history.append({
                    "role": "assistant",
                    "content": result
                })

                customer_bot.reply_to(message, result)

            except Exception as error:
                print("AI xatolik:", client_id, error)
                customer_bot.reply_to(
                    message,
                    "Texnik xatolik yuz berdi. Keyinroq urinib ko'ring."
                )

        print("Mijoz boti ishga tushdi:", bot_name)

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
# 4. YORDAMCHI FUNKSIYALAR (menyu, yaratish, ro'yxat)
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


def begin_creation(chat_id, user_id):
    """Yangi bot yaratish jarayonini boshlaydi (eski jarayon tozalanadi)."""
    user_states[user_id] = {
        "step": "name",
        "owner_id": user_id
    }

    main_bot.send_message(
        chat_id,
        "1/4. Yangi botingiz nomini yozing:\n\n"
        "Bekor qilish uchun /cancel yuboring."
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
        result += f"{number}. 🤖 {client[1]}\n"

    result += "\nYangi bot qo'shish uchun /newbot yuboring."

    main_bot.send_message(chat_id, result)


# ==========================================
# 5. ASOSIY ALTRON BOTI (buyruqlar va tugmalar)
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


# ==========================================
# 6. MIJOZ BOT YARATISH JARAYONI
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

    if step == "name":
        state["bot_name"] = value[:60]
        state["step"] = "description"

        main_bot.reply_to(
            message,
            "2/4. Bot nima ish bajarishi kerak?\n"
            "Biznesingiz va xizmatlaringiz haqida yozing."
        )

    elif step == "description":
        state["description"] = value[:3000]
        state["step"] = "token"

        main_bot.reply_to(
            message,
            "3/4. BotFather orqali yaratgan bot tokeningizni yuboring.\n\n"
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
                "4/4. OpenAI xizmatini tanlang:",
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
# 7. API XIZMATINI TANLASH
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
# 8. BOTNI SAQLASH VA YAKUNLASH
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

        user_states.pop(user_id, None)

        main_bot.send_message(
            user_id,
            "✅ Bot ma'lumotlari saqlandi!\n\n"
            f"Bot nomi: {client[2]}\n"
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
# 9. ISHGA TUSHIRISH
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
