
import os
import base64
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

# Oddiy matnli xabarlar
@bot.message_handler(content_types=['text'])
def chat_with_gpt(message):
    try:
        bot.send_chat_action(message.chat.id, 'typing')
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {
                    "role": "system",
                    "content": "Sen Altron ismli shaxsiy AI yordamchisisan. O'zbek tilida aniq javob ber."
                },
                {"role": "user", "content": message.text}
            ]
        )
        bot.reply_to(message, response.choices[0].message.content)
    except Exception as e:
        bot.reply_to(message, f"Xatolik: {str(e)}")

# Rasmni qabul qilish va tahlil qilish
@bot.message_handler(content_types=['photo'])
def analyze_photo(message):
    try:
        bot.send_chat_action(message.chat.id, 'typing')

        photo = message.photo[-1]
        file_info = bot.get_file(photo.file_id)
        image_data = bot.download_file(file_info.file_path)

        encoded_image = base64.b64encode(image_data).decode('utf-8')

        question = message.caption or "Bu rasmda nima bor? Batafsil tushuntir."

        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": question},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{encoded_image}"
                            }
                        }
                    ]
                }
            ]
        )

        bot.reply_to(message, response.choices[0].message.content)

    except Exception as e:
        bot.reply_to(message, f"Rasmni tahlil qilishda xatolik: {str(e)}")

bot.infinity_polling()@bot.message_handler(func=lambda message: True)
def maintenance_mode(message):
    bot.reply_to(
        message,
        "🔧 Altron vaqtincha texnik xizmatda. Tez orada qaytaman!"
    )

bot.infinity_polling()bot.stop_polling()

