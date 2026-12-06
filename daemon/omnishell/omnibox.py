"""Web search group (id "google"): direct URL, web search, Gemini, suggestions, keywords."""
import json
import logging
import re
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

from .i18n import _
from .text import bidi_isolate, fold

log = logging.getLogger(__name__)

# A query is worth searching once it is MIN_BYTES long in UTF-8. Counting bytes rather than characters scales with
# the script: three Latin letters, two Cyrillic, Greek, Hebrew or Arabic ones, a single Han, kana or Hangul
# character (one ideograph is already a word). The extension applies the same rule (logic.js, longEnough).
MIN_BYTES = 3


def long_enough(q: str) -> bool:
    return len(q.encode("utf-8")) >= MIN_BYTES


MAX_SUGGESTIONS = 4
DEFAULTS = Path(__file__).with_name("defaults") / "keywords.json"
ICON_URL = "web-browser-symbolic"
ICON_SEARCH = "system-search-symbolic"
ICON_GEMINI = "omnishell-gemini-symbolic"

_LOCAL = re.compile(r"^localhost(:\d+)?(/\S*)?$", re.I)
_BARE = re.compile(r"^(?P<host>[^/:?#@\s]+)(?::(?P<port>\d{1,5}))?(?P<rest>[/?#]\S*)?$")
_LABEL = re.compile(r"^[a-z0-9_-]{1,63}$", re.I)
# Schemes an item may open: a URL read from Chrome bookmarks or history, or from a web page, must
# not be able to start another program (ssh:, steam:, vscode:...) or read local files (file:).
OPENABLE_SCHEMES = frozenset({"http", "https", "mailto"})


def is_openable(url: str) -> bool:
    url = url or ""
    if any(ord(c) <= 0x20 or ord(c) == 0x7F for c in url):  # control characters hide a scheme from the checker
        return False
    try:
        return urlsplit(url).scheme.lower() in OPENABLE_SCHEMES
    except ValueError:
        return False


def _valid_host(host: str) -> bool:
    """A registrable-looking name, internationalised ones included (checked through IDNA)."""
    try:
        labels = host.encode("idna").decode("ascii").split(".")
    except UnicodeError:
        return False
    tld = labels[-1].lower()
    return (len(labels) > 1 and all(_LABEL.match(l) and not l.startswith("-") and not l.endswith("-") for l in labels)
            and (tld.startswith("xn--") or (tld.isalpha() and len(tld) >= 2)))


def _bare(t: str):
    """Match of a scheme-less host[:port][/path] whose host is a valid name, else None."""
    m = _BARE.match(t)
    return m if m and _valid_host(m["host"]) else None


def looks_like_url(text: str) -> str | None:
    t = text.strip()
    if not t or any(c.isspace() for c in t):
        return None
    if re.match(r"^https?://\S+$", t, re.I):
        try:
            return t if urlsplit(t).hostname else None
        except ValueError:  # "http://[::1", "https://x]": not a URL
            return None
    if _LOCAL.match(t):
        return "http://" + t
    if _bare(t):
        return "https://" + t
    return None


def load_keywords(path: Path | None, lang: str) -> dict[str, tuple[str, str]]:
    """Search keywords; "{lang}" in a URL template is the session language (Wikipedia edition)."""
    kw = {k: tuple(v) for k, v in json.loads(DEFAULTS.read_text()).items()}
    if path and path.exists():
        try:
            kw.update({k: (v[0], v[1]) for k, v in json.loads(path.read_text()).items()})
        except (ValueError, TypeError, IndexError, KeyError) as e:
            log.warning("keywords.json ignored (%s): %s", path, e)
    return {k: (label, tpl.replace("{lang}", lang)) for k, (label, tpl) in kw.items()}


def parse_suggest(body: bytes, content_type: str) -> list[str]:
    m = re.search(r"charset=([\w-]+)", content_type or "", re.I)
    try:
        data = json.loads(body.decode(m.group(1) if m else "utf-8"))
        return [s for s in data[1] if isinstance(s, str)]
    except (ValueError, LookupError, IndexError, TypeError):
        return []


def _item(id_, name, kind, icon, url="", description=""):
    return {"group": "google", "id": id_, "name": name, "description": description,
            "icon": icon, "kind": kind, "url": url}


def search_url(q: str) -> str:
    return "https://www.google.com/search?q=" + quote_plus(q)


def google_items(query: str, suggestions: list[str], keywords: dict) -> list[dict]:
    q = " ".join(query.split())
    if not long_enough(q):
        return []
    items = []
    head, _sep, rest = q.partition(" ")
    if rest and head in keywords:
        label, tpl = keywords[head]
        # Translators: search keyword result: "YouTube: cat videos".
        items.append(_item(f"google:kw:{head}", _("{label}: {query}").format(label=label, query=bidi_isolate(rest)), "url", ICON_SEARCH,
                           tpl.replace("{q}", quote_plus(rest))))
    elif (url := looks_like_url(q)):
        items.append(_item("google:url", _("Open {url}").format(url=bidi_isolate(q)), "url", ICON_URL, url))
    items.append(_item("google:search", _("Search “{query}” on Google").format(query=bidi_isolate(q)), "search", ICON_SEARCH, search_url(q)))
    items.append(_item("google:gemini", _("Ask Gemini: “{query}”").format(query=bidi_isolate(q)), "gemini", ICON_GEMINI))
    seen = {fold(q)}
    for s in suggestions:
        if fold(s) in seen:
            continue
        seen.add(fold(s))
        items.append(_item(f"google:sugg:{s}", s, "search", ICON_SEARCH, search_url(s)))
    n_fixed = sum(1 for i in items if not i["id"].startswith("google:sugg:"))
    return items[:n_fixed + MAX_SUGGESTIONS]
