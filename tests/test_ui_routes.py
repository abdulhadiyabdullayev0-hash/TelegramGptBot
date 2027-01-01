"""Interfeys marshrutlari: har bir tugma uchun handler borligini tekshiradi.

Botni import qilmaydi (telebot, baza talab qilinmaydi) — faqat manba matni
tahlil qilinadi, shuning uchun CI uchun yengil.
"""

import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_PATH = os.path.join(ROOT, "bot_v5_managed.py")

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

CALLBACK_LITERAL = re.compile(r'callback_data="([^"{}]+)"')
CALLBACK_PREFIX = re.compile(r'callback_data=f"([^"{}]*?)\{')
HANDLER_ANY = re.compile(r"callback_query_handler")
HANDLER_EXACT = re.compile(r'call\.data\s*==\s*"([^"]+)"')
HANDLER_CONST = re.compile(r"call\.data\s*==\s*([A-Z_][A-Z0-9_]*)")
HANDLER_PREFIX = re.compile(r'call\.data\.startswith\(\s*"([^"]+)"')
HANDLER_GROUP = re.compile(r"call\.data in \[([^\]]+)\]")
CONSTANT = re.compile(r'^([A-Z_][A-Z0-9_]*) = "([^"]+)"$', re.MULTILINE)


def read_source():
    with open(SOURCE_PATH, encoding="utf-8") as handle:
        return handle.read()


class CallbackRouteTest(unittest.TestCase):
    def setUp(self):
        self.source = read_source()
        self.constants = dict(CONSTANT.findall(self.source))
        self.handled_exact = set()
        self.handled_prefix = set()
        for block in HANDLER_ANY.split(self.source)[1:]:
            self.handled_exact.update(HANDLER_EXACT.findall(block))
            self.handled_prefix.update(HANDLER_PREFIX.findall(block))
            for name in HANDLER_CONST.findall(block):
                if name in self.constants:
                    self.handled_exact.add(self.constants[name])
            for group in HANDLER_GROUP.findall(block):
                self.handled_exact.update(re.findall(r'"([^"]+)"', group))

    def is_handled(self, value):
        return value in self.handled_exact or any(
            value.startswith(prefix) for prefix in self.handled_prefix
        )

    def test_every_button_has_handler(self):
        missing = [
            value for value in CALLBACK_LITERAL.findall(self.source)
            if not self.is_handled(value)
        ]
        self.assertEqual(missing, [], f"handlersiz tugmalar: {missing}")

    def test_every_dynamic_button_has_handler(self):
        missing = [
            prefix for prefix in CALLBACK_PREFIX.findall(self.source)
            if prefix not in self.handled_prefix and not self.is_handled(prefix)
        ]
        self.assertEqual(missing, [], f"handlersiz prefikslar: {missing}")

    def test_main_menu_callback_is_handled(self):
        self.assertIn("menu:main", self.constants.values())
        self.assertIn(self.constants["MENU_CALLBACK"], self.handled_exact)


class TemplateStructureTest(unittest.TestCase):
    """Shablonlar strukturaviy: qavsli bo'sh matn qaytmasligi kerak."""

    def test_each_template_is_structured(self):
        from templates import TEMPLATES

        self.assertTrue(TEMPLATES)
        for key, item in TEMPLATES.items():
            with self.subTest(template=key):
                self.assertIn("title", item)
                self.assertIn("about", item)
                self.assertIn("services_question", item)
                self.assertNotIn(
                    "text", item, "eski qavsli matn qaytib kelmasin"
                )
                self.assertNotIn("[", item["about"])
                self.assertNotIn("[", item["services_question"])


class CallbackDataLengthTest(unittest.TestCase):
    """Telegram callback_data 64 baytdan oshmasligi kerak."""

    def test_longest_callback_fits(self):
        source = read_source()
        longest = max(
            CALLBACK_LITERAL.findall(source), key=len, default=""
        )
        self.assertLessEqual(len(longest.encode()), 64, longest)


if __name__ == "__main__":
    unittest.main()
