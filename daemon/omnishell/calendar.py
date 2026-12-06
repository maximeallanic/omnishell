"""Google Calendar for search: events of the next 30 days, cached for 5 minutes."""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import date, datetime, timedelta
from urllib.parse import quote

from .config import boottime
from .i18n import _
from .text import matches

log = logging.getLogger(__name__)

CACHE_S = 300
WINDOW = timedelta(days=30)


class CalendarStore:
    RETRY_BASE_S = 30     # first wait after a failed load, doubled at each consecutive failure
    RETRY_MAX_S = 600
    STALE_MAX_S = 3600    # events older than this are no longer served when reloading keeps failing

    def __init__(self, api, dates, clock=datetime.now, boottime=boottime):
        self.api = api
        self.dates = dates
        self.clock = clock
        self._boottime = boottime  # retry delays: counts the time the machine slept
        self._events: list[dict] = []
        self._fetched_at = None
        self._future = None
        self._failures = 0
        self._retry_at = None
        self._lock = threading.Lock()  # searches run on several threads
        self._pool = ThreadPoolExecutor(max_workers=1)

    def _fetch(self) -> list[dict]:
        base = self.api.cal_base
        now = self.clock().astimezone()
        params = {"timeMin": now.isoformat(), "timeMax": (now + WINDOW).isoformat(),
                  "singleEvents": "true", "orderBy": "startTime", "maxResults": "250"}
        events = []
        for cal in self._items(f"{base}/users/me/calendarList"):
            if cal.get("selected") is False:
                continue
            for e in self._items(f"{base}/calendars/{quote(cal['id'], safe='@')}/events", params):
                start = e.get("start", {})
                if "dateTime" in start:
                    when = datetime.fromisoformat(start["dateTime"]).astimezone().replace(tzinfo=None)
                elif "date" in start:
                    when = date.fromisoformat(start["date"])
                else:
                    continue
                events.append({"id": f"event:{cal['id']}:{e['id']}", "summary": e.get("summary", ""),
                               "location": e.get("location", ""), "start": when,
                               "url": e.get("htmlLink", "")})
        return events

    def _items(self, url: str, params: dict | None = None):
        """Every item of a paged list, following nextPageToken until the last page."""
        token = None
        while True:
            page = self.api.get(url, {**(params or {}), **({"pageToken": token} if token else {})})
            yield from page.get("items", [])
            token = page.get("nextPageToken")
            if not token:
                return

    def _sort_key(self, e):
        s = e["start"]
        return (s if isinstance(s, datetime) else datetime.combine(s, datetime.min.time()),
                isinstance(s, datetime))

    def _ensure(self, timeout: float):
        now = self.clock()
        with self._lock:
            if self._fetched_at and (now - self._fetched_at).total_seconds() < CACHE_S:
                return
            if self._retry_at and self._boottime() < self._retry_at:
                return  # a failed load is not repeated on every keystroke
            if self._future is None:
                self._future = self._pool.submit(self._fetch)
            future = self._future
        try:
            events = future.result(timeout=timeout)
        except FutureTimeout:
            return
        except Exception as e:  # noqa: BLE001 — a failure is remembered, the next load waits
            with self._lock:
                if self._future is future:  # the first waiter to see the failure records it
                    self._future = None
                    self._failures += 1
                    wait = min(self.RETRY_BASE_S * 2 ** (self._failures - 1), self.RETRY_MAX_S)
                    wait = max(wait, getattr(e, "retry_after", None) or 0)
                    self._retry_at = self._boottime() + wait
                    log.info("Calendar unavailable (%s), next try in %d s", e, wait)
            return
        with self._lock:
            if self._future is future:
                self._future = None
                self._failures, self._retry_at = 0, None
                self._events = sorted(events, key=self._sort_key)
                self._fetched_at = self.clock()

    def reset_backoff(self) -> None:
        """The cause of a failed load may be gone (network or account back): load again at once."""
        with self._lock:
            self._failures, self._retry_at = 0, None

    def _served(self) -> list[dict]:
        """The cached events, unless the last successful load is too old to be trusted."""
        with self._lock:
            if self._fetched_at and (self.clock() - self._fetched_at).total_seconds() >= self.STALE_MAX_S:
                return []
            return self._events

    def prefetch(self, timeout: float = 30) -> None:
        self._ensure(timeout)

    def search(self, query: str, timeout: float) -> list[dict]:
        self._ensure(timeout)
        day = self.dates.day_query(query, self.clock().date())
        out = []
        for e in self._served():
            s = e["start"]
            if day is not None:
                if (s.date() if isinstance(s, datetime) else s) != day:
                    continue
                desc = self.dates.format_time(s) if isinstance(s, datetime) else _("All day")
            elif matches(query, e["summary"], e["location"]):
                desc = self.dates.format_when(s)
            else:
                continue
            out.append({"group": "agenda", "id": e["id"], "name": e["summary"], "description": desc,
                        "icon": "x-office-calendar-symbolic", "kind": "event", "url": e["url"]})
        return out
