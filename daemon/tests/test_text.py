import unittest

from omnishell.text import bidi_isolate, matches, normalize


class TestText(unittest.TestCase):
    def test_bidi_isolate(self):
        self.assertEqual(bidi_isolate("שלום"), "\u2068שלום\u2069")
        self.assertEqual(bidi_isolate(""), "")

    def test_normalize(self):
        self.assertEqual(normalize("  Réunion   d'Équipe "), "reunion d'equipe")

    def test_matches_all_words_any_field(self):
        self.assertTrue(matches("reunion lyon", "Réunion d'équipe", "Lyon 3e"))
        self.assertFalse(matches("reunion paris", "Réunion", "Lyon"))

    def test_matches_ignores_none_fields(self):
        self.assertTrue(matches("lyon", None, "Lyon"))

    def test_case_and_accents_are_ignored(self):
        self.assertTrue(matches("cafe", "Café"))
        self.assertTrue(matches("CAFÉ", "cafe crème"))
        self.assertEqual(normalize("Ǻ"), normalize("a"))
        self.assertEqual(normalize("ά"), normalize("α"))  # Greek tonos

    def test_case_folding_not_lowercasing(self):
        self.assertTrue(matches("strasse", "Straße"))
        self.assertTrue(matches("STRASSE", "Straße"))
        self.assertTrue(matches("ΣΑΣ", "σας"))

    def test_marks_that_make_letters_are_kept(self):
        self.assertFalse(matches("かき", "がぎ"))
        self.assertTrue(matches("がぎ", "がぎ"))
        self.assertTrue(matches("か", "かき"))
        self.assertFalse(matches("कि", "की"))   # Devanagari vowel signs
        self.assertFalse(matches("ก", "ข้"))     # Thai
        self.assertNotEqual(normalize("कुल"), normalize("कल"))
        self.assertNotEqual(normalize("ที่"), normalize("ทา"))
        self.assertNotEqual(normalize("กิน"), normalize("กน"))  # Thai vowel above the consonant

    def test_optional_points_and_accents_are_folded(self):
        self.assertTrue(matches("بيت", "بَيْتٌ") and matches("بَيْتٌ", "بيت"))  # Arabic
        self.assertTrue(matches("שלום", "שָׁלוֹם"))  # Hebrew points
        self.assertEqual(normalize("ёж"), normalize("еж"))
        self.assertEqual(normalize("Việt Nam"), normalize("viet nam"))
        self.assertEqual(normalize("ἀνθρώπου"), normalize("ανθρωπου"))  # polytonic Greek
        self.assertEqual((normalize(""), normalize("😀 ok")), ("", "😀 ok"))

    def test_composed_and_decomposed_forms_match(self):
        self.assertTrue(matches("é", "e\u0301"))
        self.assertTrue(matches("が", "か\u3099"))
