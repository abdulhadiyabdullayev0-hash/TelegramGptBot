# -*- coding: utf-8 -*-
"""Biznes shablonlari.

Mijoz kategoriyani tanlaydi, bot 4 ta qisqa savol beradi va bilim bazasini
o'zi tuzadi — uzun matn yozish yoki qavsli bo'sh joylarni to'ldirish shart emas.
"""

TEMPLATES = {
    "restoran": {
        "title": "🍽 Restoran / kafe",
        "about": "restoran yoki kafe: menyu, stol bron qilish, yetkazib berish.",
        "services_question": (
            "🧾 **Taomlar va narxlar**\n\n"
            "Asosiy pozitsiyalarni yozing: «osh — 45 000, lag'mon — 40 000»."
        ),
    },
    "salon": {
        "title": "💅 Go'zallik saloni",
        "about": "go'zallik saloni: soch, tirnoq, yuz va massaj xizmatlari.",
        "services_question": (
            "🧾 **Xizmatlar va narxlar**\n\n"
            "Masalan: «soch olish — 80 000, manikyur — 60 000»."
        ),
    },
    "klinika": {
        "title": "🏥 Klinika / tibbiyot",
        "about": "klinika: shifokorlar qabuli, tekshiruvlar va tahlillar.",
        "services_question": (
            "🧾 **Qabullar va narxlar**\n\n"
            "Masalan: «terapevt — 100 000, UTT — 150 000»."
        ),
    },
    "dokon": {
        "title": "🛍 Onlayn do'kon",
        "about": "onlayn do'kon: mahsulotlar, yetkazib berish va to'lov.",
        "services_question": (
            "🧾 **Mahsulotlar va narxlar**\n\n"
            "Masalan: «ko'ylak — 180 000, jinsi — 260 000»."
        ),
    },
    "xizmat": {
        "title": "🔧 Xizmat ko'rsatish",
        "about": "uyga borib xizmat ko'rsatish: ta'mirlash, o'rnatish, tozalash.",
        "services_question": (
            "🧾 **Ishlar va narxlar**\n\n"
            "Masalan: «konditsioner o'rnatish — 300 000, tozalash — 200 000»."
        ),
    },
    "oquv": {
        "title": "🎓 O'quv markazi",
        "about": "o'quv markazi: kurslar, guruhlar va sinov darslari.",
        "services_question": (
            "🧾 **Kurslar va narxlar**\n\n"
            "Masalan: «IELTS — 600 000/oy, ingliz tili — 450 000/oy»."
        ),
    },
}
