import tempfile
import threading
import time
import unittest
from datetime import date
from pathlib import Path

from gi.repository import Gio, GLib

from babel import Locale

from functools import partial
from unittest import mock

from omnishell import suggest as suggest_module
from omnishell.calendar import CalendarStore
from omnishell.dates import DateReader
from omnishell.google_api import GoogleApi
from omnishell.service import BUS_NAME, IFACE, LISTEN_TIMEOUT_MS, PATH, Deps, HubService
from omnishell.tasks import TaskStore
from omnishell.voice import FIRST_SAMPLE_S, MAX_CAPTURE_MS, CaptureError
from omnishell.whisper import INFERENCE_TIMEOUT_S, KILL_GRACE_S, PROBE_TIMEOUT_S, START_TIMEOUT_S
from tests.fake_google import FakeGoogle, FakeTokens

FR_FR = Locale.parse("fr_FR")
TODAY = date(2026, 10, 3)

from tests import private_session


class StubChrome:
    def search(self, q, limit=5):
        return [{"group": "chrome", "id": "chrome:https://github.com/", "name": "GitHub",
                 "description": "https://github.com/", "icon": "starred-symbolic", "kind": "url",
                 "url": "https://github.com/"}] if "git" in q else []


class StubListener:
    def __init__(self, on_state, result="bonjour", error=None):
        self.on_state, self.result, self.error = on_state, result, error

    def listen(self):
        self.on_state("listening", 0.5)
        time.sleep(0.3)
        if self.error:
            self.on_state("error:audio-capture", 0)
            raise self.error
        self.on_state("idle", 0)
        return self.result

    def stop(self):
        pass

    def cancel(self):
        pass


class ServiceCase(unittest.TestCase):
    """Shared fixture: a daemon service on a private bus with fake Google, whisper and listener."""

    @classmethod
    def setUpClass(cls):
        cls._private_environ = private_session.enter_private_environ()
        cls.testbus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
        cls.testbus.up()

    @classmethod
    def tearDownClass(cls):
        cls.testbus.down()
        private_session.leave_private_environ(cls._private_environ)

    def setUp(self):
        self.g = FakeGoogle()
        self.g.routes[("GET", "/users/@me/lists")] = (200, {"items": [{"id": "L1", "title": "Perso"}]})
        self.g.routes[("GET", "/users/@me/lists/@default")] = (200, {"id": "L1"})
        self.g.routes[("GET", "/lists/L1/tasks")] = (200, {"items": [
            {"id": "b", "title": "Réunion", "due": "2026-10-03T00:00:00.000Z"}]})
        self.g.routes[("GET", "/users/me/calendarList")] = (200, {"items": []})
        self.tmp = tempfile.TemporaryDirectory()
        self.tokens = FakeTokens()
        api = GoogleApi(self.tokens, tasks_base=self.g.url, cal_base=self.g.url, timeout=2)
        self.opened, self.opened_tokens, self.spawned, self.notes = [], [], [], []
        self.suggest_delay = 0.0
        self.suggestions_on = True
        self.suggested = []
        self.listener_kw = {}
        self.network_callbacks = []

        def suggest(q):
            self.suggested.append(q)
            time.sleep(self.suggest_delay)
            return [q + " suggestion"]

        self.deps = Deps(
            tokens=self.tokens, chrome=StubChrome(),
            task_store=TaskStore(api, Path(self.tmp.name, "tasks.json"), DateReader(["fr"], "DMY", FR_FR), today=lambda: TODAY),
            calendar=CalendarStore(api, DateReader(["fr"], "DMY", FR_FR)), keywords={"yt": ("YouTube", "https://y/{q}")},
            suggest=suggest, suggestions_enabled=lambda: self.suggestions_on,
            listener_factory=lambda on_state: StubListener(on_state, **self.listener_kw),
            open_uri=lambda uri, token=None: self.opened.append(uri) or self.opened_tokens.append(token), spawn=lambda argv, token=None: self.spawned.append(argv),
            notify=lambda title, body, uri=None: self.notes.append((title, body, uri)),
            state_dir=Path(self.tmp.name, "state"), summary_hour=9, whisper_loaded=lambda: False,
            today=lambda: TODAY, watch_network=self.network_callbacks.append)
        self.ctx = GLib.MainContext.new()
        self.loop = GLib.MainLoop.new(self.ctx, False)
        ready = threading.Event()

        def run():
            self.ctx.push_thread_default()
            bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            self.svc = HubService(bus, self.deps, self.ctx, on_ready=ready.set, start_timers=False)
            self.loop.run()
            self.svc.close()
            self.ctx.pop_thread_default()

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        self.assertTrue(ready.wait(5))
        self.bus = Gio.DBusConnection.new_for_address_sync(
            self.testbus.get_bus_address(),
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)

    def tearDown(self):
        self.loop.quit()
        self.thread.join(5)
        self.bus.close_sync(None)
        self.g.close()
        self.tmp.cleanup()

    def call(self, method, args=None, sig=None, timeout=10000):
        return self.bus.call_sync(BUS_NAME, PATH, IFACE, method, args, GLib.VariantType(sig) if sig else None,
                                  Gio.DBusCallFlags.NONE, timeout, None).unpack()

    def search(self, *terms):
        return self.call("Search", GLib.Variant("(as)", (list(terms),)), "(aa{sv})")[0]


    def svc_refresh(self):
        done = threading.Event()
        self.svc.call_soon(lambda: self.svc.refresh_tasks(done.set))
        self.assertTrue(done.wait(5))

