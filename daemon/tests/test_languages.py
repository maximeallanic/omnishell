"""The language guards of Omnishell (any language must work):
search text, URL detection and suggestion de-duplication, in scripts that are not Latin."""
import unittest

from omnishell.omnibox import google_items, load_keywords, looks_like_url
from omnishell.text import fold, matches, normalize

KW = load_keywords(None, "fr")


class TestSearchText(unittest.TestCase):
    def test_short_queries_in_scripts_where_a_word_is_one_or_two_letters(self):
        self.assertTrue(matches("東京", "東京タワー"))
        self.assertTrue(matches("东京", "东京 天气"))
        self.assertTrue(matches("서울", "서울 날씨"))
        self.assertTrue(matches("ก", "กรุงเทพ"))

    def test_thai_without_spaces_is_found_inside_a_run(self):
        self.assertTrue(matches("กรุงเทพ", "กรุงเทพมหานครอมรรัตนโกสินทร์"))
        self.assertFalse(matches("เชียงใหม่", "กรุงเทพมหานคร"))

    def test_arabic_marks_are_optional_and_rtl_text_is_not_reordered(self):
        self.assertTrue(matches("مدرسة", "مَدْرَسَةٌ"))
        self.assertTrue(matches("مَدْرَسَة", "مدرسة جديدة"))
        self.assertEqual(normalize("مرحبا  بالعالم"), "مرحبا بالعالم")

    def test_devanagari_vowel_signs_make_letters(self):
        self.assertFalse(matches("कि", "की"))
        self.assertTrue(matches("हिन्दी", "हिन्दी समाचार"))

    def test_combining_marks_composed_or_not(self):
        for composed, decomposed in (("é", "é"), ("ñ", "ñ"), ("한", "한"), ("が", "が")):
            self.assertEqual(normalize(composed), normalize(decomposed), composed)
            self.assertTrue(matches(composed, decomposed))

    def test_compatibility_forms_are_the_same_letter(self):
        # A Japanese or Chinese IME offers full-width Latin and half-width katakana.
        self.assertTrue(matches("ＡＢＣ", "abc"))
        self.assertTrue(matches("abc", "ＡＢＣ"))
        self.assertTrue(matches("ｶﾀｶﾅ", "カタカナ"))
        self.assertTrue(matches("ﾊﾟﾝ", "パン"))
        self.assertFalse(matches("ﾊﾝ", "パン"))   # the semi-voiced mark still makes another letter
        self.assertTrue(matches("ﬁn", "FIN"))

    def test_fold_keeps_accents_but_not_form_or_case(self):
        self.assertEqual(fold("  Écó  "), fold("écó"))
        self.assertEqual(fold("é"), fold("É"))
        self.assertNotEqual(fold("cafe"), fold("café"))
        self.assertEqual(fold("STRASSE"), fold("Straße"))


class TestUrls(unittest.TestCase):
    def test_internationalised_names_and_tlds(self):
        for url in ("例え.テスト", "пример.рф", "مثال.السعودية", "उदाहरण.भारत", "ตัวอย่าง.ไทย", "東京.jp", "한국.한국",
                    "bücher.example:8080/x", "école.fr", "école.fr"):
            self.assertEqual(looks_like_url(url), "https://" + url, url)

    def test_words_are_not_urls(self):
        for text in ("東京", "東京 タワー", "مرحبا", "हिन्दी", "กรุงเทพ", "a.b", "été.", ".fr", "東京。"):
            self.assertIsNone(looks_like_url(text), text)


class TestSuggestions(unittest.TestCase):
    def ids(self, query, suggestions):
        return [i["name"] for i in google_items(query, suggestions, KW) if i["id"].startswith("google:sugg:")]

    def test_a_suggestion_equal_to_the_query_is_dropped_whatever_the_form_or_case(self):
        self.assertEqual(self.ids("éco", ["éco", "écologie"]), ["écologie"])
        self.assertEqual(self.ids("STRASSE", ["Straße", "Straßburg"]), ["Straßburg"])
        self.assertEqual(self.ids("\u1112\u1161\u11ab\u1100\u116e\u11a8", ["한국", "한국어"]), ["한국어"])
        self.assertEqual(self.ids("東京", ["東京", "東京タワー"]), ["東京タワー"])

    def test_accents_still_tell_two_suggestions_apart(self):
        self.assertEqual(self.ids("cafe", ["café"]), ["café"])


if __name__ == "__main__":
    unittest.main()
