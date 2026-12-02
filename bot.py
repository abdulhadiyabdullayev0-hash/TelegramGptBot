

import os
import telebot
from openai import OpenAI

BOT_TOKEN = os.environ.get("BOT_TOKEN")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY")

bot = telebot.TeleBot(BOT_TOKEN)
client = OpenAI(api_key=OPENAI_API_KEY)

@bot.message_handler(commands=['start'])
def send_welcome(message):
    bot.reply_to(message, """Salom, landavur! 😂

Men Abdulhadiy yaratgan Altronman.

Sendek miyasi yo‘qlarga miya bera olmayman, lekin savollaringga javob berishga tayyorman, ahmoq! 🤝""")

@bot.message_handler(func=lambda message: True)
def chat_with_gpt(message):
    try:
        bot.send_chat_action(message.chat.id, 'typing')
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {
                    "role": "system",
                    "content": "Sen Altron ismli, Abdulhadiy yaratgan shaxsiy AI yordamchisisan. O'zbek tilida aniq javob ber."
                },
                {"role": "user", "content": message.text}
            ]
        )
        bot.reply_to(message, response.choices[0].message.content)
    except Exception as e:
        bot.reply_to(message, f"Xatolik: {str(e)}")

bot.infinity_polling()
