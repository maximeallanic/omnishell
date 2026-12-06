"""Text normalization for searches (case and accents ignored)."""
import unicodedata

def bidi_isolate(text: str) -> str:
    """Text typed by the person or read from Google put inside a translated sentence, in a first-strong isolate
    (U+2068 ... U+2069): its own direction decides how it is drawn and it does not bend the punctuation of a sentence
    written in the other direction. Invisible when both agree."""
    return f"\u2068{text}\u2069" if text else ""


def _optional_mark(c: str) -> bool:
    """A combining mark that is an optional accent or vowel point, by canonical combining class:
    200 and above are generic accents (above, below, attached) and 10-36 are the Hebrew, Arabic
    and Syriac points. The other classes (0, 7-9 and the script-specific ones of Telugu, Thai, Lao,
    Tibetan) make letters: dakuten, Indic vowel signs, Thai vowels."""
    cls = unicodedata.combining(c)
    return cls >= 200 or 10 <= cls <= 36


def fold(s: str) -> str:
    """Identity of a text for comparing two strings: canonically equal texts (NFC or NFD, as an IME or a file
    system hands them over) and texts differing only by letter case are the same, accents are kept."""
    return " ".join(unicodedata.normalize("NFC", s or "").casefold().split())


def normalize(s: str) -> str:
    # NFKD, not NFD: compatibility forms are one letter written two ways (full-width "ＡＢＣ" and half-width "ｶﾀｶﾅ"
    # from a Japanese or Chinese IME, ligatures, circled digits), and a search must not depend on which one was typed.
    kept = [c for c in unicodedata.normalize("NFKD", s or "") if not _optional_mark(c)]
    # NFC again so a kept mark is composed with its base: "か" must not match the start of "が".
    return " ".join(unicodedata.normalize("NFC", "".join(kept)).casefold().split())


def matches(query: str, *fields: str | None) -> bool:
    words = normalize(query).split()
    hay = [normalize(f) for f in fields if f]
    return bool(words) and all(any(w in h for h in hay) for w in words)
