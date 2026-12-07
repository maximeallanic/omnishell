"""Dates in the scripts and conventions the first version did not read: Arabic, Japanese, Chinese (both scripts),
Hindi, Thai, German, Serbian in Latin, and the numeric date orders glibc writes with flags and month names."""
import locale
import subprocess
import unittest
from datetime import date

from babel import Locale

from omnishell.dates import DateReader, date_order_of, dateparser_code, session_date_order, session_languages
from omnishell.session_locale import wikipedia_language

TODAY = date(2026, 12, 7)   # a Monday
LOC = Locale.parse("en_US")


def reader(*languages):
    return DateReader(list(languages), None, LOC)


class TestDateOrder(unittest.TestCase):
    def test_formats_glibc_writes(self):
        cases = {"%d/%m/%y": "DMY", "%m/%d/%y": "MDY", "%Y/%m/%d": "YMD", "%e.%m.%Y": "DMY",
                 "%-d/%-m/%y": "DMY", "%d/%m/%Ey": "DMY", "%d %b, %Y": "DMY", "%A, %B %d, %Y": "MDY",
                 "%a, %Y.eko %bren %da": "YMD", "%OY/%Om/%Od": "YMD"}
        for fmt, order in cases.items():
            self.assertEqual(date_order_of(fmt), order, fmt)

    def test_a_format_without_the_three_fields_gives_none(self):
        self.assertIsNone(date_order_of("%d/%m"))
        self.assertIsNone(date_order_of(""))

    def test_every_installed_locale_has_an_order(self):
        names = subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split()
        saved = locale.setlocale(locale.LC_TIME)
        tried = 0
        try:
            for name in names:
                if "utf8" not in name.lower():
                    continue
                try:
                    locale.setlocale(locale.LC_TIME, name)
                except locale.Error:
                    continue
                tried += 1
                self.assertIsNotNone(session_date_order(), f"{name}: {locale.nl_langinfo(locale.D_FMT)}")
        finally:
            locale.setlocale(locale.LC_TIME, saved)
        if not tried:
            self.skipTest("no UTF-8 locale installed")


class TestSessionLanguages(unittest.TestCase):
    def test_script_and_territory_pick_the_dateparser_code(self):
        for name, code in {"fr_FR.UTF-8": "fr", "sr_RS@latin": "sr-Latn", "uz_UZ@cyrillic": "uz-Cyrl",
                           "zh_TW.UTF-8": "zh-Hant", "zh_HK": "zh-Hant", "zh_CN.UTF-8": "zh", "no_NO": "nb",
                           "ar_EG.UTF-8": "ar", "ja_JP.UTF-8": "ja", "hi_IN": "hi", "th_TH": "th", "de_DE": "de"}.items():
            self.assertEqual(dateparser_code(name), code, name)

    def test_session_list(self):
        self.assertEqual(session_languages({"LANGUAGE": "zh_TW:sr@latin:en", "LANG": "C.UTF-8"}),
                         ["zh-Hant", "sr-Latn", "en"])


class TestTrailingDates(unittest.TestCase):
    def check(self, languages, cases):
        for text, expected in cases.items():
            self.assertEqual(reader(*languages).parse_trailing_date(text, TODAY), expected, text)

    def test_tomorrow_in_scripts_with_and_without_spaces(self):
        tomorrow = date(2026, 12, 8)
        self.check(["ar"], {"اشتري حليب غدا": ("اشتري حليب", tomorrow)})
        self.check(["ja"], {"牛乳を買う 明日": ("牛乳を買う", tomorrow)})
        self.check(["zh"], {"买牛奶 明天": ("买牛奶", tomorrow), "买牛奶明天": ("买牛奶", tomorrow)})
        self.check(["hi"], {"दूध खरीदें कल": ("दूध खरीदें", tomorrow)})
        self.check(["th"], {"ซื้อนม พรุ่งนี้": ("ซื้อนม", tomorrow)})
        self.check(["de"], {"Milch kaufen morgen": ("Milch kaufen", tomorrow)})
        self.check(["fr"], {"acheter du lait demain": ("acheter du lait", tomorrow)})

    def test_month_and_day_written_as_numbers_in_japanese_and_chinese(self):
        # dateparser reads "12月24日" as the year 2112 in Japanese and not at all in Chinese.
        self.check(["ja"], {"牛乳を買う 12月24日": ("牛乳を買う", date(2026, 12, 24)),
                            "牛乳を買う 1月5日": ("牛乳を買う", date(2027, 1, 5))})
        self.check(["zh"], {"买牛奶 12月24日": ("买牛奶", date(2026, 12, 24))})
        self.assertEqual(reader("ja").day_query("12月24日", TODAY), date(2026, 12, 24))
        self.assertIsNone(reader("ja").day_query("2月30日", TODAY))

    def test_traditional_chinese_needs_its_own_code(self):
        self.check(["zh-Hant"], {"買牛奶 後天": ("買牛奶", date(2026, 12, 9)), "買牛奶 週五": ("買牛奶", date(2026, 12, 11))})
        self.assertEqual(reader("zh").parse_trailing_date("買牛奶 後天", TODAY), ("買牛奶 後天", None))

    def test_serbian_in_latin_script(self):
        self.check(["sr-Latn"], {"kupi mleko sutra": ("kupi mleko", date(2026, 12, 8))})

    # Known limit, no list of articles and prepositions exists in dateparser or CLDR: "el viernes", "يوم الجمعة" and
    # "am 24.12." leave their first word at the end of the title (the date is still read).
    def test_the_words_dateparser_puts_before_the_date_leave_the_title(self):
        self.check(["de"], {"Milch kaufen am Freitag": ("Milch kaufen", date(2026, 12, 11))})


class TestWikipedia(unittest.TestCase):
    def test_subdomain_exists_for_filipino(self):
        self.assertEqual(wikipedia_language(Locale.parse("fil_PH")), "tl")
        self.assertEqual(wikipedia_language(Locale.parse("ja_JP")), "ja")


if __name__ == "__main__":
    unittest.main()
