"""D-Bus service io.github.maximeallanic.Omnishell: search, tasks, voice, summary."""
import json
import logging
import math
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from gi.repository import Gio, GLib

from .google_api import ApiError, NoAccountError, OfflineError
from .i18n import _
from .errors import user_message
from .config import boottime, private_dir, write_private
from .tasks import NEW_TASK_PREFIX
from .notify import next_summary_time, summary_due, summary_text
from .text import bidi_isolate
from .omnibox import google_items, long_enough, search_url
from .voice import CAPTURE_BUDGET_S, CaptureError
from .whisper import TRANSCRIBE_BUDGET_S, TranscribeError

log = logging.getLogger(__name__)

BUS_NAME = "io.github.maximeallanic.Omnishell"
PATH = "/io/github/maximeallanic/Omnishell"
IFACE = "io.github.maximeallanic.Omnishell"
ERR = "io.github.maximeallanic.Omnishell.Error."
SEARCH_TIMEOUT = 1.5
LISTEN_MARGIN_S = 5  # D-Bus round trips and the hand-off to the worker pool
# Client-side timeout for Listen, published as the ListenTimeout property: every step of a Listen
# is bounded below it, so a client never gives up while the daemon is still working.
LISTEN_TIMEOUT_MS = int((CAPTURE_BUDGET_S + TRANSCRIBE_BUDGET_S + LISTEN_MARGIN_S) * 1000)
REFRESH_S = 300
SUMMARY_RETRY_BASE_S = 60  # wait after a failed summary refresh, doubled at each failure
SUMMARY_RETRY_MAX_S = 900
TASKS_URL = "https://tasks.google.com/"
NODE = Gio.DBusNodeInfo.new_for_xml((Path(__file__).with_name("introspection.xml")).read_text())


def setup_item() -> dict:
    """Search result shown instead of Calendar and Tasks while no Google account is set up."""
    return {"group": "agenda", "id": "setup", "name": _("Connect your Google account"),
            "description": _("Settings → Online Accounts"), "icon": "avatar-default-symbolic",
            "kind": "setup", "url": ""}


class Busy(Exception):
    pass


ERRORS = [(ApiError, "Api"), (OfflineError, "Offline"), (NoAccountError, "NoAccount"),
          (CaptureError, "AudioCapture"), (TranscribeError, "Transcribe"), (Busy, "Busy")]


@dataclass
class Deps:
    tokens: object  # goa.GoaTokens: has_account() never blocks, watch(callback) on account changes
    chrome: object
    task_store: object
    calendar: object
    keywords: dict
    suggest: Callable[[str], list]
    suggestions_enabled: Callable[[], bool]  # the user's "search-suggestions" switch, read before every request
    listener_factory: Callable
    open_uri: Callable[[str, str | None], None]  # (uri, xdg-activation token of the user action or None)
    spawn: Callable[[list, str | None], None]  # (argv, xdg-activation token of the user action or None)
    notify: Callable
    state_dir: Path
    summary_hour: int
    whisper_loaded: Callable[[], bool]
    today: Callable[[], date] = date.today
    watch_network: Callable | None = None  # watch_network(callback(online: bool))


def _strs(d: dict) -> dict:
    return {k: GLib.Variant("s", str(v)) for k, v in d.items()}


def _token(platform_data: dict) -> str | None:
    """The xdg-activation token the caller minted for its user action, if it sent a usable one."""
    token = platform_data.get("activation-token")
    return token if isinstance(token, str) and token else None


class HubService:
    def __init__(self, bus, deps: Deps, ctx=None, on_ready=None, start_timers=True):
        self.bus = bus
        self.d = deps
        self.ctx = ctx or GLib.MainContext.default()
        self.pool = ThreadPoolExecutor(max_workers=24, thread_name_prefix="hub")
        self.io = ThreadPoolExecutor(max_workers=48, thread_name_prefix="io")
        self._last: dict[str, dict] = {}
        self._sugg: OrderedDict[str, list] = OrderedDict()
        self._lock = threading.Lock()
        self._listener = None
        self._status = self._compute_status()
        self._sources = []
        self._summary_deferred = None
        self._summary_running = False
        self._summary_failures = 0
        self._summary_retry_at = 0.0  # no network attempt for the summary before this instant
        self._timers = start_timers
        self._summary_src = None  # the one timer of the summary, armed on the next instant it can act
        self._sleep_sub = None
        self._system_bus = None
        self._monotonic = boottime
        self._reg = bus.register_object(PATH, NODE.interfaces[0], self._on_call, self._on_get, None)
        self.d.tokens.watch(self._on_account)
        if self.d.watch_network:
            self.d.watch_network(self._on_network)
        self._own = Gio.bus_own_name_on_connection(bus, BUS_NAME, Gio.BusNameOwnerFlags.NONE,
                                                   lambda *_: on_ready and on_ready(), None)
        if start_timers:
            self.call_soon(self.refresh_tasks)
            self.call_soon(self.prefetch_calendar)
            self._every(REFRESH_S, self.refresh_tasks)
            self._every(REFRESH_S, self.prefetch_calendar)
            # One timer, armed on the instant the summary can next act (not a poll every minute). It counts
            # monotonic time, which stops during sleep: the wake-up from sleep arms it again on the wall clock.
            self.call_soon(self._summary_tick)
            self._system_bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)  # logind lives on the system bus
            self._sleep_sub = self._system_bus.signal_subscribe(
                "org.freedesktop.login1", "org.freedesktop.login1.Manager", "PrepareForSleep",
                "/org/freedesktop/login1", None, Gio.DBusSignalFlags.NONE, self._on_prepare_for_sleep)

    def close(self):
        if self._sleep_sub is not None:
            self._system_bus.signal_unsubscribe(self._sleep_sub)
        for s in self._sources:
            s.destroy()
        if self._summary_src is not None:
            self._summary_src.destroy()
        Gio.bus_unown_name(self._own)
        self.bus.unregister_object(self._reg)
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.io.shutdown(wait=False, cancel_futures=True)

    # --- boucle ------------------------------------------------------------
    def call_soon(self, fn, *args):
        src = GLib.idle_source_new()
        src.set_callback(lambda *_: (fn(*args), False)[1])
        src.attach(self.ctx)

    def _every(self, seconds, fn):
        src = GLib.timeout_source_new_seconds(seconds)
        src.set_callback(lambda *_: (fn(), True)[1])
        src.attach(self.ctx)
        self._sources.append(src)

    def _background(self, fn, done=None):
        """Run fn on the pool; any exception is logged, and done always runs back on the main loop."""
        def job():
            try:
                fn()
            except Exception:  # noqa: BLE001 — background job: nobody reads the future, so log it here
                log.exception("background job %s failed", getattr(fn, "__qualname__", fn))
            finally:
                if done:
                    self.call_soon(done)
        self.pool.submit(job)

    def _emit(self, name, params=None):
        self.bus.emit_signal(None, PATH, IFACE, name, params)

    # --- D-Bus -------------------------------------------------------------
    def _on_get(self, _conn, _sender, _path, _iface, prop):
        if prop == "ListenTimeout":
            return GLib.Variant("u", LISTEN_TIMEOUT_MS)
        return GLib.Variant("a{sv}", {k: GLib.Variant("b", v) for k, v in self._status.items()})

    def _on_call(self, _conn, _sender, _path, _iface, method, params, inv):
        args = params.unpack()
        deadline = time.monotonic() + SEARCH_TIMEOUT  # counted from the moment the call arrives
        handlers = {
            "Search": (lambda: self._search(*args, deadline=deadline), lambda r: GLib.Variant("(aa{sv})", ([_strs(i) for i in r],))),
            "Activate": (lambda: self._activate(*args[:2], token=_token(args[2])), None),
            "ListTasks": (lambda: self.d.task_store.tasks(),
                          lambda r: GLib.Variant("(aa{sv})", ([_strs(t) for t in r],))),
            "CompleteTask": (lambda: self._complete(*args), None),
            "AddTask": (lambda: self._add(*args), lambda r: GLib.Variant("(a{sv})", (_strs(r),))),
            "Listen": (self._listen, lambda r: GLib.Variant("(s)", (r,))),
        }
        if method == "StopListen" or method == "CancelListen":
            lst = self._listener
            if lst:
                (lst.stop if method == "StopListen" else lst.cancel)()
            inv.return_value(None)
            return
        if method == "Listen":
            with self._lock:
                if self._listener:
                    inv.return_dbus_error(ERR + "Busy", user_message(Busy(), "Busy"))
                    return
                try:
                    self._listener = self.d.listener_factory(self._on_listen_state)
                except Exception as e:  # noqa: BLE001 — answered to the client, never left pending
                    self._reply_error(inv, e)
                    return
        work, wrap = handlers[method]
        self.pool.submit(self._run, inv, work, wrap)

    def _run(self, inv, work, wrap):
        try:
            # Building the reply is part of the call: a result that cannot be encoded as a D-Bus
            # variant must come back as an error, not leave the invocation unanswered.
            result = work()
            reply = wrap(result) if wrap else None
        except Exception as e:  # noqa: BLE001 — returned to the D-Bus client
            self._reply_error(inv, e)
            return
        inv.return_value(reply)

    def _reply_error(self, inv, e):
        name = next((n for cls, n in ERRORS if isinstance(e, cls)), None)
        if name is None:
            log.exception("unexpected error")
            name = "Failed"
        else:  # the technical detail stays in the journal; the person gets a translated sentence
            log.warning("call failed (%s): %s: %s", name, type(e).__name__, e)
        inv.return_dbus_error(ERR + name, user_message(e, name))

    # --- recherche ---------------------------------------------------------
    def _suggest(self, q):
        if not self.d.suggestions_enabled():
            return []  # switched off: no request, and earlier answers are not shown either
        with self._lock:
            if q in self._sugg:
                self._sugg.move_to_end(q)
                return self._sugg[q]
        r = self.d.suggest(q)
        with self._lock:
            self._sugg[q] = r
            while len(self._sugg) > 200:
                self._sugg.popitem(last=False)
        return r

    def _agenda(self, q):
        if not self.d.tokens.has_account():
            return [setup_item()]
        out = []
        nt = self.d.task_store.new_item(q)
        if nt:
            out.append(nt)
        out += self.d.calendar.search(q, SEARCH_TIMEOUT - 0.1)
        out += self.d.task_store.search(q)
        return out

    def _search(self, terms, deadline=None):
        q = " ".join(" ".join(terms).split())
        if not long_enough(q):
            return []
        deadline = deadline or time.monotonic() + SEARCH_TIMEOUT
        futures = [self.io.submit(self._suggest, q), self.io.submit(self.d.chrome.search, q),
                   self.io.submit(self._agenda, q)]

        def wait(f):
            try:
                return f.result(timeout=max(0.0, deadline - time.monotonic()))
            except Exception as e:  # noqa: BLE001 — a failing group does not block the others
                log.debug("search group skipped: %r", e)
                return []

        sugg, chrome, agenda = (wait(f) for f in futures)
        items = google_items(q, sugg, self.d.keywords) + chrome + agenda
        with self._lock:
            self._last = {i["id"]: i for i in items}
        return items

    def _activate(self, id_, terms, token=None):
        q = " ".join(terms)
        if id_ == "task:new":
            text = q.strip()
            self._add(text[len(NEW_TASK_PREFIX):] if text.startswith(NEW_TASK_PREFIX) else text)
            return
        if id_ == "setup":
            self.d.spawn(["gnome-control-center", "online-accounts"], token)
            return
        item = self._last.get(id_)
        if item is None:
            if id_ == "google:search":
                self.d.open_uri(search_url(q), token)
            return
        if item["kind"] == "setup":
            self.d.spawn(["gnome-control-center", "online-accounts"], token)
        elif item["kind"] in ("url", "search", "event", "task") and item["url"]:
            self.d.open_uri(item["url"], token)

    # --- tasks -------------------------------------------------------------
    def _complete(self, list_id, task_id):
        try:
            self.d.task_store.complete(list_id, task_id)
        finally:
            self.call_soon(self._after_tasks_change, True)

    def _add(self, text):
        t = self.d.task_store.add(text)
        self.call_soon(self._after_tasks_change, True)
        return t

    def _after_tasks_change(self, changed):
        # The extension also rereads the tasks when only the state (online, account) changed.
        if self._update_status() or changed:
            self._emit("TasksChanged")

    def _on_network(self, online):
        """Network is back: tasks and calendar are reloaded right away (without waiting for the 5 min cycle)."""
        if online:
            self._summary_retry_now()
            self.d.calendar.reset_backoff()
            self.refresh_tasks()
            self.prefetch_calendar()

    def _on_account(self):
        """Google account added, removed or signed in again: status now, tasks and agenda reloaded."""
        self._after_tasks_change(False)
        if self.d.tokens.has_account():
            self._summary_retry_now()
            self.d.calendar.reset_backoff()
            self.refresh_tasks()
            self.prefetch_calendar()

    def refresh_tasks(self, done=None):
        def work():
            changed = False
            try:
                changed = self.d.task_store.refresh()
            except (ApiError, NoAccountError) as e:
                log.info("Tasks not refreshed: %s", e)
            failed = self.d.task_store.take_failed_ops() if self.d.task_store.failed_ops else []
            for op in failed:
                self.d.notify(_("Google Tasks"), _("Change not saved: {task}").format(task=bidi_isolate(op.get("title") or op.get("id"))))
            self.call_soon(self._after_tasks_change, changed or bool(failed))
        self._background(work, done)

    def prefetch_calendar(self):
        self._background(self.d.calendar.prefetch)

    # --- state -------------------------------------------------------------
    def _compute_status(self):
        return {"account": bool(self.d.tokens.has_account()), "online": bool(self.d.task_store.online),
                "whisper_loaded": bool(self.d.whisper_loaded()), "multi_list": bool(self.d.task_store.multi_list)}

    def _update_status(self) -> bool:
        new = self._compute_status()
        if new == self._status:
            return False
        self._status = new
        self.bus.emit_signal(None, PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                             GLib.Variant("(sa{sv}as)", (IFACE, {"Status": self._on_get(*[None] * 4, "Status")}, [])))
        return True

    # --- voix --------------------------------------------------------------
    def _on_listen_state(self, state, level):
        self._emit("ListenState", GLib.Variant("(sd)", (state, float(level))))

    def _listen(self):
        try:
            return self._listener.listen()
        finally:
            with self._lock:
                self._listener = None
            self.call_soon(self._update_status)

    # --- summary -----------------------------------------------------------
    def _summary_state(self) -> Path:
        return self.d.state_dir / "summary.json"

    def _last_sent(self):
        try:
            return date.fromisoformat(json.loads(self._summary_state().read_text())["last_sent"])
        except (OSError, ValueError, KeyError):
            return None

    def _check_summary(self):
        if (not self._summary_running and self._monotonic() >= self._summary_retry_at
                and summary_due(datetime.now(), self._last_sent(), self.d.summary_hour)):
            self._summary_running = True
            self.run_summary(self._summary_done)

    def _summary_done(self):
        self._summary_running = False
        self._arm_summary()

    def _summary_tick(self):
        self._check_summary()
        self._arm_summary()

    def _summary_delay(self, now: datetime) -> float:
        """Seconds until the summary can next act: its hour, or the end of the wait after a failure."""
        until_hour = (next_summary_time(now, self._last_sent(), self.d.summary_hour) - now).total_seconds()
        return max(until_hour, self._summary_retry_at - self._monotonic(), 1.0)

    def _arm_summary(self):
        """(Re)arm the single summary timer; nothing while a run is under way, its end arms it again."""
        if not self._timers or self._summary_running:
            return
        if self._summary_src is not None:
            self._summary_src.destroy()
        src = GLib.timeout_source_new_seconds(max(1, math.ceil(self._summary_delay(datetime.now()))))
        src.set_callback(lambda *_: (self._summary_tick(), False)[1])
        src.attach(self.ctx)
        self._summary_src = src

    def _on_prepare_for_sleep(self, _c, _s, _p, _i, _n, params):
        (going_to_sleep,) = params.unpack()
        if not going_to_sleep:
            self._summary_tick()

    def run_summary(self, done=None):
        def work():
            try:
                # A summary built from a stale cache would be wrong and would use up the day: when the
                # refresh fails (offline at login, API error, no account yet), nothing is recorded and
                # the summary timer tries again after the wait until the tasks are fresh.
                try:
                    self.d.task_store.refresh()
                except (ApiError, NoAccountError, OfflineError) as e:
                    self._defer_summary(f"{type(e).__name__}: {e}")
                    return
                if not self.d.task_store.online:  # TaskStore.refresh() absorbs OfflineError itself
                    self._defer_summary("offline")
                    return
                self._summary_deferred = None
                self._summary_failures = 0
                text = summary_text(self.d.task_store.tasks())
                # Recorded before notifying: if the state cannot be written, the retry
                # must not repeat the notification.
                private_dir(self.d.state_dir)
                write_private(self._summary_state(), json.dumps({"last_sent": self.d.today().isoformat()}))
                if text:
                    self.d.notify(_("Google Tasks"), text, TASKS_URL)
            except Exception as e:
                # Unexpected failure: the retry timer must not replay it at full speed; the error
                # still reaches _background, which logs it with its traceback.
                self._defer_summary(f"{type(e).__name__}: {e}")
                raise
        self._background(work, done)

    def _defer_summary(self, reason: str):
        """Log why the summary waits, once per reason: the retry runs every minute."""
        self._summary_failures += 1
        wait = min(SUMMARY_RETRY_BASE_S * 2 ** (self._summary_failures - 1), SUMMARY_RETRY_MAX_S)
        self._summary_retry_at = self._monotonic() + wait
        if reason != self._summary_deferred:
            log.info("Daily summary deferred, tasks not refreshed (next try in %d s): %s", wait, reason)
            self._summary_deferred = reason

    def _summary_retry_now(self):
        """The network or the account came back: the summary no longer waits out its delay."""
        self._summary_failures = 0
        self._summary_retry_at = 0.0
        self._arm_summary()
