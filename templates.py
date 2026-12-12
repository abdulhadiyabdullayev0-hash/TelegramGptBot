# -*- coding: utf-8 -*-
"""Tayyor biznes shablonlari.

Mijoz 3-qadamda kategoriyani tanlaydi, matn avtomatik to'ldiriladi.
Kvadrat qavs ichidagi joylarni mijoz o'zi almashtiradi yoki
«Shunday qoldirish» bosadi — bot ularni to'qib chiqarmaydi.
"""

TEMPLATES = {
    "restoran": {
        "title": "🍽 Restoran / kafe",
        "text": (
            "Nomi: [biznes nomi]\n"
            "Manzil: [shahar, tuman, ko'cha, uy]\n"
            "Ish vaqti: [kunlar va soatlar]\n"
            "Menyu va narxlar: [asosiy taomlar, ichimliklar, o'rtacha chek]\n"
            "Yetkazib berish: [bor-yo'qligi, hudud, muddat, narxi]\n"
            "Stol bron qilish: [telefon yoki shartlar]\n"
            "To'lov: [naqd, karta, Click/Payme]\n\n"
            "Tez-tez so'raladigan savollar:\n"
            "— Stolni bron qilsa bo'ladimi? [javob]\n"
            "— Yetkazib berish qancha turadi? [javob]\n"
            "— Tug'ilgan kun uchun alohida joy bormi? [javob]"
        ),
    },
    "salon": {
        "title": "💅 Go'zallik saloni",
        "text": (
            "Nomi: [biznes nomi]\n"
            "Manzil: [shahar, tuman, ko'cha, uy]\n"
            "Ish vaqti: [kunlar va soatlar]\n"
            "Xizmatlar va narxlar: [soch, tirnoq, yuz, massaj va h.k.]\n"
            "Yozilish: [telefon yoki @username]\n"
            "To'lov: [naqd, karta, oylik]\n\n"
            "Tez-tez so'raladigan savollar:\n"
            "— Bugunga joy bormi? [javob]\n"
            "— [Xizmat] narxi qancha? [javob]\n"
            "— Karta bilan to'lasa bo'ladimi? [javob]"
        ),
    },
    "klinika": {
        "title": "🏥 Klinika / tibbiyot",
        "text": (
            "Nomi: [biznes nomi]\n"
            "Manzil: [shahar, tuman, ko'cha, uy]\n"
            "Ish vaqti: [kunlar va soatlar]\n"
            "Qabullar: [qaysi shifokorlar, qaysi kunlari]\n"
            "Narxlar: [konsultatsiya, asosiy tekshiruvlar]\n"
            "Yozilish: [telefon yoki @username]\n"
            "To'lov: [naqd, karta]\n\n"
            "Tez-tez so'raladigan savollar:\n"
            "— Qabulga qanday yozilaman? [javob]\n"
            "— Tahlil natijasi qachon chiqadi? [javob]\n"
            "— Navbatda kutish kerakmi? [javob]"
        ),
    },
    "dokon": {
        "title": "🛍 Onlayn do'kon",
        "text": (
            "Nomi: [biznes nomi]\n"
            "Manzil yoki yetkazish hududi: [shahar, tuman]\n"
            "Ish vaqti: [kunlar va soatlar]\n"
            "Mahsulotlar: [kategoriyalar, asosiy tovarlar, narxlar]\n"
            "Yetkazib berish: [muddat, narx, bepul yetkazish chegarasi]\n"
            "Buyurtma berish: [telefon, @username yoki sayt]\n"
            "To'lov: [naqd, karta, Click/Payme]\n"
            "Qaytarish: [shartlar]\n\n"
            "Tez-tez so'raladigan savollar:\n"
            "— Buyurtmani qanday beraman? [javob]\n"
            "— Yetkazib berish qancha vaqt oladi? [javob]\n"
            "— Tovarni almashtirsa bo'ladimi? [javob]"
        ),
    },
    "xizmat": {
        "title": "🔧 Xizmat ko'rsatish",
        "text": (
            "Nomi: [biznes nomi]\n"
            "Xizmatlar: [nima bilan shug'ullanasiz]\n"
            "Narxlar: [asosiy ishlar va taxminiy narxlar]\n"
            "Ish vaqti: [kunlar va soatlar]\n"
            "Hudud: [qayerga borasiz]\n"
            "Chaqirish: [telefon yoki @username]\n"
            "Kafolat: [muddat va shartlar]\n\n"
            "Tez-tez so'raladigan savollar:\n"
            "— Uyga kelib ishlaysizmi? [javob]\n"
            "— Qancha turadi? [javob]\n"
            "— Qancha vaqtda bajariladi? [javob]"
        ),
    },
    "oquv": {
        "title": "🎓 O'quv markazi",
        "text": (
            "Nomi: [biznes nomi]\n"
            "Manzil: [shahar, tuman, ko'cha, uy]\n"
            "Kurslar: [nomlari, davomiyligi, narxi]\n"
            "Jadval: [kunlar va vaqtlar]\n"
            "Yozilish: [telefon yoki @username]\n"
            "Sinov darsi: [bor-yo'qligi, sharti]\n"
            "To'lov: [naqd, karta, bo'lib to'lash]\n\n"
            "Tez-tez so'raladigan savollar:\n"
            "— Kurs qancha turadi? [javob]\n"
            "— Guruh qachon boshlanadi? [javob]\n"
            "— Sinov darsiga yozilsa bo'ladimi? [javob]"
        ),
    },
}
