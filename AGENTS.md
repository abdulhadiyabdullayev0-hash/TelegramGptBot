# ALTron AI — loyiha qo'llanmasi

Telegram bot platformasi: mijoz 5 daqiqada o'z AI botini yaratadi.
Sayt: `altronai.uz` · Bot: `@Altron_Abdulhadiy_bot` · Aloqa: `+998 50 666 94 07`

## Tuzilma

- `bot_v5_managed.py` — asosiy fayl (bot + landing HTTP server + admin panel)
- `docs/index.html` — landing, `docs/demo.html` — 4 niche jonli demo
- `docs/taklifnoma.html` — bir varaqli taklifnoma, `docs/video.html` — Instagram uchun animatsiya
- `docs/shablonlar.md`, `docs/sotuv-skriptlari.md`, `docs/video-skriptlar.md` — sotuv materiallari
- `templates.py` — bot turlari uchun tayyor matnlar
- `modules/accountant/` — «Shaxsiy hisobchi» moduli (DB, hisobot, widget)
- `widgets/accountant.html` — hisobchi HTML widget (≤32 KB, ≤4 KB zlib)
- `tests/` — hisobchi testlari: `python -m unittest discover -s tests`

## Ishga tushirish va test

```bash
python -m py_compile bot_v5_managed.py
```

Lokal HTTP test (tarmoqqa chiqmasdan):

```python
import os, base64, sys, time
os.environ.update({"BOT_TOKEN": "1:x", "OWNER_ID": "1",
  "MASTER_KEY": base64.urlsafe_b64encode(b"x"*32).decode(),
  "OPENAI_API_KEY": "t", "DB_PATH": "/tmp/t.db", "PORT": "8094"})
sys.path.insert(0, ".")
import bot_v5_managed as m
m.init_db(); m.start_landing_server(); time.sleep(1.5)
```

`requests`, `telebot`, `openai`, `cryptography`, `edge-tts`, `imageio-ffmpeg` kerak.

## Deploy

`origin/main` ga push → Railway avtomatik deploy (~3 daqiqa). Tekshirish:

```bash
curl -s https://altronai.uz/health   # {"ok": true, "bots": N, "model": ...}
```

## Marshrutlar

`/` `/app` `/hisobchi` `/health` `/robots.txt` `/sitemap.xml` `/logo.jpg` `/demo` `/taklifnoma`
`/shablonlar` `/skriptlar` `/video` `/video-skriptlar` `/api/questions`
`POST /api/demo` (JSON `{niche, message}`) · `POST /api/tts` (JSON `{text}` → `audio/mpeg`)

## Tuzoqlar (takrorlamang)

- **telebot 4.x**: `download_file(file_path)` **baytlarni qaytaradi**; eski API fayl obyektini olardi. Fayl obyekti berilsa `TypeError`.
- **Gemini audio**: `input_audio` faqat **mp3/wav** qabul qiladi. Telegram ovozi `.oga` (opus) → `audio_to_mp3()` orqali o'giriladi (`imageio-ffmpeg`).
- **Gemini `/audio/transcriptions`**: mavjud emas (404). Ovozni matnga o'girish faqat `chat/completions` + `input_audio` orqali.
- **Model nomi**: `gemini-2.5-flash` yangi kalitlar uchun yopilgan → `gemini-3.5-flash-lite`.
- **TTS**: `edge-tts`, o'zbek ovozlari `uz-UZ-MadinaNeural` (ayol), `uz-UZ-SardorNeural` (erkak). Bepul, kalitsiz.
- **Landing HTML** `_doc_html(name, fallback)` orqali beriladi; yangi sahifa qo'shsang `docs/` ga fayl qo'y va route qo'sh.
- **Widget (hisobchi)**: `sendWidget` faqat telebot ≥4.38 da bor. Limitlar: HTML 32768 bayt, zlib(9) 4096 bayt, `chat_data` 1024 bayt, `request(data)` 64 bayt, `answerWidgetQuery` 15 soniya ichida. Widgetda `input`/`fetch` yo'q — summa chat orqali yoziladi. Production'da widget faqat bot bilan shaxsiy chatda ko'rinadi.

## Admin buyruqlar

- `/tozala` — o'z test botlari ro'yxati, `/tozala tasdiq` — o'chirish (faqat `ADMIN_IDS`)

## Mahsulot pozitsiyasi

Ikki variant, ikkisi ham saytda ko'rsatilgan:
1. **O'zi yasaydi** — 5 daqiqa, bepul sinov (kirish eshigi)
2. **Tayyorlab berish** — 300 000 so'm bir marta, 1–2 kunda (asosiy daromad)

Oylik tarif 250 000 so'm, marja ~90%.

## Hozirgi holat

- LLM: Gemini (`gemini-3.5-flash-lite`), env orqali almashtiriladi
- Ovoz: kirish (Gemini audio) + chiqish (edge-tts) ishlaydi
- Mijozlar: hali to'lovchi mijoz yo'q — birinchi navbatda sotuv va talabni tekshirish
