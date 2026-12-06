
# ==========================================
# 4. ASOSIY ALTRON BOTI (YANGILANGAN)
# ==========================================

def get_main_menu():
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(
        types.InlineKeyboardButton(
            "🤖 O'z botimni yaratish",
            callback_data="create_bot"
        )
    )
    keyboard.add(
        types.InlineKeyboardButton(
            "🎄 Yangi yil AI-Qorbobo yaratish",
            callback_data="create_newyear_bot"
        )
    )
    keyboard.add(
        types.InlineKeyboardButton(
            "📋 Mening botlarim",
            callback_data="my_bots"
        )
    )
    return keyboard


@main_bot.message_handler(commands=["start"])
def start(message):
    user_states.pop(message.from_user.id, None)
    main_bot.send_message(
        message.chat.id,
        "⚡️ **ALTRON AI tizimiga xush kelibsiz!**\n\n"
        "Kod yozmasdan, 1 soniyada o'zingizning aqlli AI-botingizni "
        "yoki bayramona AI-Qorbobo botingizni ishga tushiring.\n\n"
        "👇 Kerakli bo'limni tanlang:",
        parse_mode="Markdown",
        reply_markup=get_main_menu()
    )


@main_bot.message_handler(commands=["newbot"])
def cmd_newbot(message):
    user_states[message.from_user.id] = {
        "step": "name",
        "owner_id": message.from_user.id
    }
    main_bot.send_message(
        message.chat.id,
        "1/4. Yangi botingiz nomini yozing:\n"
        "*(Bekor qilish uchun /cancel)*",
        parse_mode="Markdown"
    )


@main_bot.message_handler(commands=["newyear"])
def cmd_newyear(message):
    user_states[message.from_user.id] = {
        "step": "token",
        "owner_id": message.from_user.id,
        "bot_name": "AI Qorbobo 2027 🎅",
        "description": (
            "Siz Shimoliy qutbdan kelgan sehrli, quvnoq va mehribon AI-Qorbobosiz! "
            "Foydalanuvchilarni kirib kelayotgan Yangi 2027-yil bilan samimiy, "
            "hazil-mutoyibali va sehrli uslubda tabriklang, ularga 2027-yil uchun "
            "ijobiy bashoratlar va tilaklar ayting. Doimo bayramona kayfiyatda bo'ling."
        )
    }
    main_bot.send_message(
        message.chat.id,
        "🎄 **Yangi yil AI-Qorbobo rejimi tanlandi!**\n\n"
        "Barcha sozlamalar avtomatik tayyorlandi. Endi @BotFather orqali "
        "yaratgan bot tokeningizni yuboring:\n\n"
        "*(Bekor qilish uchun /cancel)*",
        parse_mode="Markdown"
    )


@main_bot.message_handler(commands=["mybots"])
def cmd_mybots(message):
    user_states.pop(message.from_user.id, None)
    clients = get_user_clients(message.from_user.id)

    if not clients:
        main_bot.send_message(
            message.chat.id,
            "Sizda hali yaratilgan botlar yo'q.",
            reply_markup=get_main_menu()
        )
        return

    result = "📋 **Sizning botlaringiz:**\n\n"
    for client in clients:
        result += f"🤖 {client[1]}\n"

    main_bot.send_message(message.chat.id, result, parse_mode="Markdown")


@main_bot.message_handler(commands=["help"])
def cmd_help(message):
    user_states.pop(message.from_user.id, None)
    main_bot.send_message(
        message.chat.id,
        "ℹ️ **Qanday foydalaniladi?**\n\n"
        "1. Telegramda @BotFather ga kiring va `/newbot` buyrug'i bilan yangi bot oching.\n"
        "2. Sizga berilgan **API Token** ni nusxalab oling.\n"
        "3. Shu yerga qaytib **O'z botimni yaratish** tugmasini bosing va tokenni kiriting.\n\n"
        "Jarayonni to'xtatish uchun: /cancel",
        parse_mode="Markdown"
    )


@main_bot.message_handler(commands=["cancel"])
def cancel(message):
    user_states.pop(message.from_user.id, None)
    main_bot.reply_to(
        message,
        "❌ Jarayon bekor qilindi.",
        reply_markup=get_main_menu()
    )


@main_bot.callback_query_handler(
    func=lambda call: call.data in ["create_bot", "create_newyear_bot", "my_bots"]
)
def menu_callbacks(call):
    main_bot.answer_callback_query(call.id)
    call.message.from_user = call.from_user

    if call.data == "create_bot":
        cmd_newbot(call.message)
    elif call.data == "create_newyear_bot":
        cmd_newyear(call.message)
    elif call.data == "my_bots":
        cmd_mybots(call.message)
