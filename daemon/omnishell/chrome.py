"""Chrome search group: bookmarks then history, read locally (a Chromium-family profile)."""
import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import quote

from gi.repository import GLib

from .omnibox import is_openable
from .text import matches, normalize

log = logging.getLogger(__name__)

EPOCH_DELTA = 11644473600
# Profile folders tried, in order, under $XDG_CONFIG_HOME (Chrome and Chromium share the profile format).
BROWSER_DIRS = ("google-chrome", "chromium")
COPY_MIN_INTERVAL = 60  # minimal seconds between two reads of the history
FULL_REBUILD_S = 3600  # an incremental read never sees deleted rows: re-read everything this often
RETRY_MAX_S = 600  # longest wait after repeated failures to read the history


def find_chrome_root(config_dir: Path | None = None) -> Path:
    """First browser profile folder that exists; the first candidate when none does (search then finds nothing)."""
    base = Path(config_dir or GLib.get_user_config_dir())
    for name in BROWSER_DIRS:
        if (base / name).is_dir():
            return base / name
    return base / BROWSER_DIRS[0]


class ChromeIndex:
    def __init__(self, root: Path | None = None, cache_dir: Path | None = None, clock=time.time):
        # cache_dir is kept for callers that still pass it: the history is read in place, nothing is cached.
        self.root = Path(root or find_chrome_root())
        self.clock = clock
        self._read_mtime = None
        self._read_at = None
        self._full_at = None
        self._watermark = 0  # newest last_visit_time seen
        self._by_id: dict[int, tuple[str, str, str, int, int]] = {}  # id -> (normalized text, title, url, visit count, date)
        self._rows: list[tuple[str, str, str, int, int]] = []
        self._rows_key = None
        self._failed_key = None  # source that could not be read: not read again until it changes
        self._worker: threading.Thread | None = None
        self._failures = 0
        self._backoff_until = 0.0
        # Searches run concurrently in the service's io pool; only one thread copies and rebuilds.
        self._refresh_lock = threading.Lock()

    def _profile(self) -> Path:
        try:
            name = json.loads((self.root / "Local State").read_text())["profile"]["last_used"]
        except (OSError, ValueError, KeyError, TypeError):
            name = "Default"
        return self.root / (name or "Default")

    def _bookmarks(self, profile: Path) -> list[tuple[str, str]]:
        try:
            roots = json.loads((profile / "Bookmarks").read_text())["roots"]
        except (OSError, ValueError, KeyError, TypeError):
            return []
        out = []

        def walk(node):
            if not isinstance(node, dict):
                return
            if node.get("type") == "url":
                out.append((node.get("name", ""), node.get("url", "")))
            for child in node.get("children", []):
                walk(child)

        for root in roots.values():
            walk(root)
        return out

    def _history(self, profile: Path) -> list[tuple[str, str, str, int, int]]:
        """Normalised history, refreshed only when the source changes (a keystroke is a plain scan).

        The first build has nothing to serve yet and runs in the calling search. Later rebuilds
        (an incremental read of the new rows) run on a background thread while searches keep scanning the
        previous index; only one rebuild runs at a time.
        """
        if self._rows_key is None:
            self._refresh(profile)
        elif self._needs_refresh(profile) and (self._worker is None or not self._worker.is_alive()):
            self._worker = threading.Thread(target=self._refresh, args=(profile,), name="chrome-index", daemon=True)
            self._worker.start()
        return self._rows

    def _needs_refresh(self, profile: Path) -> bool:
        try:
            mtime = (profile / "History").stat().st_mtime
        except OSError:
            return False
        now = self.clock()
        return (mtime != self._read_mtime and now >= self._backoff_until
                and (self._read_at is None or now - self._read_at >= COPY_MIN_INTERVAL))

    def _refresh(self, profile: Path) -> None:
        if not self._refresh_lock.acquire(blocking=False):
            return
        try:
            if self.clock() < self._backoff_until:
                return
            try:
                self._rebuild(profile)
            except (sqlite3.DatabaseError, OSError) as e:
                # Chrome was writing during the read, or the disk refuses it: keep the previous
                # index, and wait longer after each consecutive failure before reading again.
                if isinstance(e, sqlite3.DatabaseError):
                    self._read_mtime = None  # the next attempt reads afresh
                self._failures += 1
                wait = min(COPY_MIN_INTERVAL * 2 ** (self._failures - 1), RETRY_MAX_S)
                self._backoff_until = self.clock() + wait
                if self._failures == 1:
                    log.warning("Chrome history unavailable (%s), keeping the previous index, retrying in %d s", e, wait)
            else:
                if self._failures:
                    log.info("Chrome history readable again")
                self._failures, self._backoff_until = 0, 0.0
        finally:
            self._refresh_lock.release()

    def _rebuild(self, profile: Path) -> None:
        path = profile / "History"
        try:
            st = path.stat()
        except OSError:
            return
        key = (str(path), st.st_mtime, st.st_size)
        if key in (self._rows_key, self._failed_key):
            return
        now = self.clock()
        full = self._rows_key is None or self._full_at is None or now - self._full_at >= FULL_REBUILD_S
        try:
            rows = self._read_history(path, None if full else self._watermark)
        except sqlite3.DatabaseError:
            self._failed_key = key
            raise
        if full:
            self._by_id, self._full_at = {}, now
        for rid, url, title, visits, last in rows:
            self._by_id[rid] = (normalize(f"{title or ''} {url}"), title, url, visits or 0, last or 0)
            self._watermark = max(self._watermark, last or 0)
        self._rows = list(self._by_id.values())
        self._rows_key = key
        self._read_mtime, self._read_at = st.st_mtime, now

    def _read_history(self, path: Path, since: int | None = None) -> list[tuple[int, str, str, int, int]]:
        """Rows of `urls`, only those visited at or after `since` when given.

        Chrome keeps the live database locked, so it is opened read-only and immutable: no lock is taken
        and nothing is copied. A read torn by a concurrent write raises sqlite3.DatabaseError (the caller
        keeps the previous index and retries later).
        """
        db = sqlite3.connect(f"file:{quote(str(path))}?mode=ro&immutable=1", uri=True)
        cols = "SELECT id, url, title, visit_count, last_visit_time FROM urls"
        args = () if since is None else (since,)
        cond = "" if since is None else "last_visit_time >= ?"
        try:
            try:
                where = " AND ".join(c for c in ("hidden = 0", cond) if c)
                return db.execute(f"{cols} WHERE {where}", args).fetchall()
            except sqlite3.OperationalError as e:
                if "hidden" not in str(e):
                    raise
                return db.execute(cols + (f" WHERE {cond}" if cond else ""), args).fetchall()
        finally:
            db.close()

    def search(self, query: str, limit: int = 5) -> list[dict]:
        if not self.root.exists():
            return []
        profile = self._profile()
        out, seen = [], set()

        def add(name, url, icon):
            if url in seen or not is_openable(url):
                return
            seen.add(url)
            out.append({"group": "chrome", "id": f"chrome:{url}", "name": name or url,
                        "description": url, "icon": icon, "kind": "url", "url": url})

        for name, url in self._bookmarks(profile):
            if matches(query, name, url):
                add(name, url, "starred-symbolic")
        now = self.clock()
        words = normalize(query).split()
        scored = []
        for hay, title, url, visits, last in self._history(profile):
            if words and all(w in hay for w in words):
                days = max(0.0, (now - (last / 1_000_000 - EPOCH_DELTA)) / 86400)
                scored.append((visits / (1 + days), title, url))
        for _, title, url in sorted(scored, key=lambda s: s[0], reverse=True):
            add(title, url, "document-open-recent-symbolic")
        return out[:limit]
