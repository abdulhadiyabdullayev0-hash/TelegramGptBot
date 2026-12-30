# -*- coding: utf-8 -*-
"""Shaxsiy Hisobchi — HTML widget yuborish va yangilash.

Widget HTML statik: holat `chat_data` orqali beriladi, shuning uchun bitta
HTML barcha foydalanuvchilarga xizmat qiladi (foydalanuvchi ma'lumoti HTML
ichiga hech qachon yozilmaydi).
"""

import json
import zlib
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parents[2] / "widgets" / "accountant.html"

MAX_HTML = 32768
MAX_ZLIB = 4096

_cache = {"mtime": None, "html": ""}


def load_html():
    stamp = HTML_PATH.stat().st_mtime
    if _cache["mtime"] != stamp:
        _cache["html"] = HTML_PATH.read_text(encoding="utf-8")
        _cache["mtime"] = stamp
    return _cache["html"]


def sizes(html=None):
    text = load_html() if html is None else html
    raw = text.encode("utf-8")
    return {"raw": len(raw), "zlib": len(zlib.compress(raw, 9))}


def validate(html=None):
    """Telegram limitlari: 32768 bayt HTML, 4096 bayt zlib(9)."""
    info = sizes(html)
    if info["raw"] > MAX_HTML:
        raise ValueError(f"Widget HTML juda katta: {info['raw']} > {MAX_HTML}")
    if info["zlib"] > MAX_ZLIB:
        raise ValueError(f"Widget siqilganda juda katta: {info['zlib']} > {MAX_ZLIB}")
    return info


def _fmt(amount):
    return f"{int(amount):,}".replace(",", " ")


def caption_from_state(state_json):
    """Eski mijozlar widgetni ko'rsatmasa, raqamlar caption'da qoladi."""
    try:
        data = json.loads(state_json)
    except (TypeError, ValueError):
        return "Shaxsiy hisobchi"
    return (
        f"Balans: {_fmt(data.get('bal', 0))} so'm · "
        f"Kirim: +{_fmt(data.get('inc', 0))} · "
        f"Chiqim: −{_fmt(data.get('exp', 0))}\n"
        "Kirim/chiqim yozish uchun summani yozing, masalan: 50 000 taksi"
    )


def send_dashboard(bot, chat_id, state_json, caption=None):
    validate()
    return bot.send_widget(
        chat_id,
        load_html(),
        chat_data=state_json,
        allow_queries=True,
        caption=caption or caption_from_state(state_json),
        disable_notification=True,
    )


def update_dashboard(bot, chat_id, message_id, state_json):
    return bot.edit_message_widget_data(
        chat_id=chat_id, message_id=message_id, chat_data=state_json
    )
