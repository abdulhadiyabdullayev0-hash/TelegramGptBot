

import os
import telebot
from telebot import types
from openai import OpenAI

# =====================================================
# 1. API KALITLAR VA SOZLAMALAR
# =====================================================

TELEGRAM_TOKEN = os.getenv(
    "TELEGRAM_TOKEN",
    "SIZNING_TELEGRAM_BOT_TOKENINGIZ"
)

OPENAI_API_KEY = os.getenv(
    "OPENAI_API_KEY",
    "SIZNING_OPENAI_API_KALITINGIZ"
)

ADMIN_ID =  7947862404 # Adminning Telegram ID raqami

# Kalitlar mavjudligini tekshirish
if not TELEGRAM_TOKEN or TELEGRAM_TOKEN == "SIZNING_TELEGRAM_BOT_TOKENINGIZ":
    raise ValueError("TELEGRAM_TOKEN kiritilmagan!")

if not OPENAI_API_KEY or OPENAI_API_KEY == "SIZNING_OPENAI_API_KALITINGIZ":
    raise ValueError("OPENAI_API_KEY kiritilmagan!")

if ADMIN_ID == 123456789:
    raise ValueError("ADMIN_ID ni haqiqiy Telegram ID bilan almashtiring!")

bot = telebot.TeleBot(TELEGRAM_TOKEN)
client = OpenAI(api_key=OPENAI_API_KEY)

# =====================================================
# 2. FOYDALANUVCHI MA'LUMOTLARI
# =====================================================

user_lang = {}
user_sessions = {}

# =====================================================
# 3. INTERFEYS MATNLARI (3 TIL)
# =====================================================

TEXTS = {
    "uz": {
        "welcome": (
            "Assalomu alaykum, {name}! 👋\n\n"
            "Men Altron AI — bizneslar uchun 24/7 ishlaydigan "
            "aqlli Telegram-menejerlar yaratuvchi tizimman.\n\n"
            "✅ Mijozlar savollariga 3 soniyada javob beraman\n"
            "✅ Tunda va dam olish kunlari ham buyurtma olaman\n"
            "✅ Mijoz raqamini olib, sizga tayyor holda uzataman\n\n"
            "👇 Qanday ishlashimni hoziroq sinab ko'ring:"
        ),
        "btn_demo": "🤖 Demo-botni sinab ko'rish",
        "btn_order": "🚀 O'z biznesimga bot buyurtma qilish",
        "btn_contact": "📞 Telefon raqam qoldirish",
        "btn_lang": "🌐 Tilni o'zgartirish",
        "demo_start": (
            "🏥 Demo-rejim yoqildi!\n\n"
            "Tasavvur qiling, men 'Altron Med' stomatologiya "
            "klinikasi administratoriman. Mendan narxlar, "
            "manzil yoki xizmatlar haqida xohlagan savolingizni so'rang:\n"
            "(Masalan: Tish tozalash qancha turadi?)"
        ),
        "order_text": (
            "💼 Ajoyib tanlov!\n\n"
            "Biznesingiz uchun shunday AI-menejer yaratib berishimiz "
            "uchun quyidagi telefon raqam qoldirish tugmasini bosing "
            "yoki raqamingizni yozib qoldiring.\n\n"
            "Shuningdek, biznesingiz qaysi sohada ekanligini "
            "yozsangiz, sizga mos taklif tayyorlaymiz!"
        ),
        "contact_saved": (
            "✅ Rahmat! Raqamingiz qabul qilindi. "
            "Mutaxassisimiz tez orada siz bilan bog'lanadi."
        ),
        "error": (
            "⚠️ Kechirasiz, qisqa texnik uzilish yuz berdi. "
            "Birozdan so'ng qayta urinib ko'ring."
        )
    },

    "ru": {
        "welcome": (
            "Здравствуйте, {name}! 👋\n\n"
            "Я Altron AI — система создания умных "
            "Telegram-менеджеров 24/7 для вашего бизнеса.\n\n"
            "✅ Отвечаю на вопросы клиентов за 3 секунды\n"
            "✅ Принимаю заявки ночью и в выходные\n"
            "✅ Собираю контакты клиентов и передаю их вам\n\n"
            "👇 Проверьте мою работу прямо сейчас:"
        ),
        "btn_demo": "🤖 Протестировать Демо-бота",
        "btn_order": "🚀 Заказать бота для бизнеса",
        "btn_contact": "📞 Оставить номер телефона",
        "btn_lang": "🌐 Сменить язык",
        "demo_start": (
            "🏥 Демо-режим активирован!\n\n"
            "Представьте, что я администратор стоматологической "
            "клиники 'Altron Med'. Задайте мне любой вопрос "
            "о ценах, услугах или адресе:\n"
            "(Например: Сколько стоит чистка зубов?)"
        ),
        "order_text": (
            "💼 Отличный выбор!\n\n"
            "Чтобы заказать такого AI-менеджера для вашего бизнеса, "
            "нажмите кнопку 'Оставить номер телефона' или напишите "
            "ваш номер/Telegram в чат.\n\n"
            "Также укажите сферу вашего бизнеса, и мы подготовим "
            "персональное предложение!"
        ),
        "contact_saved": (
            "✅ Спасибо! Ваш номер принят. "
            "Наш специалист скоро свяжется с вами."
        ),
        "error": (
            "⚠️ Извините, произошел временный сбой. "
            "Пожалуйста, попробуйте чуть позже."
        )
    },

    "en": {
        "welcome": (
            "Hello, {name}! 👋\n\n"
            "I am Altron AI — an intelligent 24/7 "
            "Telegram AI-Manager system for businesses.\n\n"
            "✅ Answer customer inquiries in 3 seconds\n"
            "✅ Capture leads & bookings 24/7 without days off\n"
            "✅ Send qualified customer contacts straight to you\n\n"
            "👇 Test how I work right now:"
        ),
        "btn_demo": "🤖 Test Demo Bot",
        "btn_order": "🚀 Order a Bot for My Business",
        "btn_contact": "📞 Share Phone Number",
        "btn_lang": "🌐 Change Language",
        "demo_start": (
            "🏥 Demo Mode Activated!\n\n"
            "Imagine I am the AI receptionist for "
            "'Altron Med' Dental Clinic. Ask me anything "
            "about prices, services, or working hours:\n"
            "(Example: How much does teeth cleaning cost?)"
        ),
        "order_text": (
            "💼 Great choice!\n\n"
            "To get a custom AI-Manager for your business, "
            "please click 'Share Phone Number' below or "
            "type your phone/contact info here.\n\n"
            "Let us know your business niche so we can "
            "prepare a tailored demo!"
        ),
        "contact_saved": (
            "✅ Thank you! Your contact has been received. "
            "Our specialist will reach out shortly."
        ),
        "error": (
            "⚠️ Sorry, a temporary technical issue occurred. "
            "Please try again in a moment."
        )
    }
}

# =====================================================
# 4. UNIVERSAL SYSTEM PROMPT
# =====================================================

DEMO_SYSTEM_PROMPT = """
You are the smart 24/7 AI-Manager for 'Altron Med'
modern dental clinic.

CRITICAL RULE:
Always reply in the EXACT SAME LANGUAGE that the user
is writing in (Uzbek, Russian, or English).

Clinic Information:
- Location: Tashkent / Andijan
- International branch available
- Working hours: Daily 08:00 - 22:00 (7 days a week)

Services & Prices:
- Consultation & Check-up: Free
- Teeth Cleaning (AirFlow): 250,000 UZS ($25)
- Dental Filling: 300,000 - 500,000 UZS ($30 - $45)
- Tooth Extraction: 150,000 - 400,000 UZS ($15 - $35)
- Dental Implants: From 3,500,000 UZS ($300+)

Behavior Rules:
1. Be polite, warm, concise, and professional.
2. Maximum 3-4 short sentences per reply.
3. Guide the conversation toward booking an appointment
   or leaving a phone number for a free consultation.
4. Never invent clinic information or prices.
5. If information is unavailable, suggest contacting
   the clinic administrator.
"""

# =====================================================
# 5. TIL TANLASH TUGMALARI
# =====================================================

def lang_keyboard():
    markup = types.InlineKeyboardMarkup()

    markup.row(
        types.InlineKeyboardButton(
            "🇺🇿 O'zbekcha",
            callback_data="lang_uz"
        ),
        types.InlineKeyboardButton(
            "🇷🇺 Русский",
            callback_data="lang_ru"
        ),
        types.InlineKeyboardButton(
            "🇬🇧 English",
            callback_data="lang_en"
        )
    )

    return markup

# =====================================================
# 6. ASOSIY MENYU
# =====================================================

def main_menu(lang="uz"):
    t = TEXTS[lang]

    markup = types.ReplyKeyboardMarkup(
        resize_keyboard=True
    )

    markup.add(
        types.KeyboardButton(t["btn_demo"])
    )

    markup.add(
        types.KeyboardButton(t["btn_order"]),
        types.KeyboardButton(
            t["btn_contact"],
            request_contact=True
        )
    )

    markup.add(
        types.KeyboardButton(t["btn_lang"])
    )

    return markup

# =====================================================
# 7. START BUYRUG'I
# =====================================================

@bot.message_handler(commands=["start"])
def send_welcome(message):

    bot.send_message(
        message.chat.id,
        "🇺🇿 Tilni tanlang / 🇷🇺 Выберите язык / 🇬🇧 Choose language:",
        reply_markup=lang_keyboard()
    )

# =====================================================
# 8. TIL TANLANGANDA
# =====================================================

@bot.callback_query_handler(
    func=lambda call: call.data.startswith("lang_")
)
def set_language(call):

    lang = call.data.split("_")[1]
    user_id = call.from_user.id

    if lang not in TEXTS:
        bot.answer_callback_query(
            call.id,
            "Noto'g'ri til tanlandi!"
        )
        return

    user_lang[user_id] = lang

    user_sessions[user_id] = [
        {
            "role": "system",
            "content": DEMO_SYSTEM_PROMPT
        }
    ]

    bot.answer_callback_query(call.id)

    try:
        bot.delete_message(
            call.message.chat.id,
            call.message.message_id
        )
    except Exception:
        pass

    welcome_msg = TEXTS[lang]["welcome"].format(
        name=call.from_user.first_name or "Friend"
    )

    bot.send_message(
        call.message.chat.id,
        welcome_msg,
        reply_markup=main_menu(lang)
    )

# =====================================================
# 9. KONTAKT YUBORILGANDA
# =====================================================

@bot.message_handler(content_types=["contact"])
def handle_contact(message):

    user_id = message.from_user.id
    lang = user_lang.get(user_id, "uz")

    phone = message.contact.phone_number
    name = message.from_user.first_name or "Noma'lum"

    username = (
        f"@{message.from_user.username}"
        if message.from_user.username
        else "Yo'q"
    )

    # Faqat foydalanuvchining o'z kontaktini tasdiqlash
    if (
        message.contact.user_id is not None
        and message.contact.user_id != user_id
    ):
        bot.send_message(
            message.chat.id,
            "Iltimos, o'zingizning telefon raqamingizni yuboring."
        )
        return

    bot.send_message(
        message.chat.id,
        TEXTS[lang]["contact_saved"],
        reply_markup=main_menu(lang)
    )

    admin_text = (
        "🔥 YANGI MIJOZ (LID) KELDI!\n\n"
        f"🌐 Til: {lang.upper()}\n"
        f"👤 Ismi: {name}\n"
        f"📱 Raqami: {phone}\n"
        f"🔗 Username: {username}\n"
        f"🆔 Telegram ID: {user_id}"
    )

    try:
        bot.send_message(
            ADMIN_ID,
            admin_text
        )
    except Exception as e:
        print(f"Admin xabari xatosi: {e}")

# =====================================================
# 10. BARCHA MATNLI XABARLAR
# =====================================================

@bot.message_handler(
    content_types=["text"]
)
def handle_message(message):

    user_id = message.from_user.id
    lang = user_lang.get(user_id, "uz")
    t = TEXTS[lang]
    text = message.text.strip()

    # Tilni o'zgartirish
    if text in [
        TEXTS["uz"]["btn_lang"],
        TEXTS["ru"]["btn_lang"],
        TEXTS["en"]["btn_lang"]
    ]:

        bot.send_message(
            message.chat.id,
            "🇺🇿 Tilni tanlang / 🇷🇺 Выберите язык / 🇬🇧 Choose language:",
            reply_markup=lang_keyboard()
        )

        return

    # Demo rejimi
    if text in [
        TEXTS["uz"]["btn_demo"],
        TEXTS["ru"]["btn_demo"],
        TEXTS["en"]["btn_demo"]
    ]:

        user_sessions[user_id] = [
            {
                "role": "system",
                "content": DEMO_SYSTEM_PROMPT
            }
        ]

        bot.send_message(
            message.chat.id,
            t["demo_start"],
            reply_markup=main_menu(lang)
        )

        return

    # Buyurtma berish
    if text in [
        TEXTS["uz"]["btn_order"],
        TEXTS["ru"]["btn_order"],
        TEXTS["en"]["btn_order"]
    ]:

        bot.send_message(
            message.chat.id,
            t["order_text"],
            reply_markup=main_menu(lang)
        )

        return

    # Matn ichidagi telefon raqamini aniqlash
    digits = [
        char for char in text
        if char.isdigit()
    ]

    if len(digits) >= 9:

        bot.send_message(
            message.chat.id,
            t["contact_saved"],
            reply_markup=main_menu(lang)
        )

        username = (
            f"@{message.from_user.username}"
            if message.from_user.username
            else "Yo'q"
        )

        admin_text = (
            f"🔥 YANGI MIJOZ RAQAM QOLDIRDI ({lang.upper()}):\n\n"
            f"👤 Ismi: {message.from_user.first_name}\n"
            f"🔗 Username: {username}\n"
            f"🆔 Telegram ID: {user_id}\n"
            f"💬 Xabar: {text}"
        )

        try:
            bot.send_message(
                ADMIN_ID,
                admin_text
            )
        except Exception as e:
            print(f"Admin xabari xatosi: {e}")

        return

    # =================================================
    # 11. OPENAI / CHATGPT JAVOBI
    # =================================================

    if user_id not in user_sessions:

        user_sessions[user_id] = [
            {
                "role": "system",
                "content": DEMO_SYSTEM_PROMPT
            }
        ]

    # Foydalanuvchi xabarini tarixga qo'shish
    user_sessions[user_id].append(
        {
            "role": "user",
            "content": text
        }
    )

    # Suhbat tarixini cheklash
    if len(user_sessions[user_id]) > 11:

        user_sessions[user_id] = (
            [user_sessions[user_id][0]]
            + user_sessions[user_id][-10:]
        )

    # Bot yozmoqda...
    bot.send_chat_action(
        message.chat.id,
        "typing"
    )

    try:

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=user_sessions[user_id],
            temperature=0.7
        )

        ai_reply = (
            response.choices[0].message.content
            or "Kechirasiz, hozir javob tayyorlay olmadim."
        )

        # AI javobini tarixga qo'shish
        user_sessions[user_id].append(
            {
                "role": "assistant",
                "content": ai_reply
            }
        )

        bot.send_message(
            message.chat.id,
            ai_reply,
            reply_markup=main_menu(lang)
        )

    except Exception as e:

        print(f"OpenAI xatosi: {e}")

        # Xatolik yuz berganda noto'g'ri tarixni olib tashlash
        if (
            user_sessions[user_id]
            and user_sessions[user_id][-1]["role"] == "user"
        ):
            user_sessions[user_id].pop()

        bot.send_message(
            message.chat.id,
            t["error"],
            reply_markup=main_menu(lang)
        )

# =====================================================
# 12. BOTNI ISHGA TUSHIRISH
# =====================================================

print("===================================")
print("       ALTRON AI ISHGA TUSHDI")
print("       3 TILLI AI MANAGER")
print("===================================")

bot.infinity_polling(
    skip_pending=True,
    timeout=30,
    long_polling_timeout=30
)
