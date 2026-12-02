

import os
import telebot
from openai import OpenAI

BOT_TOKEN = os.environ.get("BOT_TOKEN")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY")

MAINTENANCE_MODE = True

bot = telebot.TeleBot(BOT_TOKEN)
client = OpenAI(api_key=OPENAI_API_KEY)

@bot.message_handler(func=lambda message: True)
def handle_message(message):

    if MAINTENANCE_MODE:
        bot.reply_to(
            message,
            "🔧 Altron vaqtincha texnik xizmatda. Tez orada qaytaman!"
        )
        return

    if message.text == "/start":
        bot.reply_to(message, "Salom! Men Altronman.")
        return

    bot.reply_to(message, "Altron ishlayapti!")

bot.infinity_polling()
