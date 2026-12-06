import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.service_case import *  # noqa: F401,F403
from tests.service_case import ServiceCase


class TestServiceSummary(ServiceCase):
    def test_network_back_refreshes_tasks_and_calendar(self):
        url = self.deps.task_store.api.tasks_base
        self.deps.task_store.api.tasks_base = "http://127.0.0.1:9"  # hors ligne
        self.svc_refresh()
        self.assertFalse(self.deps.task_store.online)
        self.deps.task_store.api.tasks_base = url
        got = []
        sub = self.bus.signal_subscribe(BUS_NAME, IFACE, "TasksChanged", PATH, None, 0, lambda *a: got.append(a))
        before = len(self.g.made("GET", "/users/@me/lists"))
        self.assertEqual(len(self.network_callbacks), 1)
        self.svc.call_soon(self.network_callbacks[0], True)
        deadline = time.monotonic() + 3
        while not got and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(0.01)
        self.bus.signal_unsubscribe(sub)
        self.assertGreater(len(self.g.made("GET", "/users/@me/lists")), before)
        self.assertTrue(self.g.made("GET", "/users/me/calendarList"))
        self.assertTrue(self.deps.task_store.online)
        self.assertTrue(got, "TasksChanged expected: the offline state changed even though the tasks did not")

    def test_account_change_updates_status_and_reloads(self):
        self.assertEqual(len(self.tokens.watchers), 1)
        props = []
        sub = self.bus.signal_subscribe(BUS_NAME, "org.freedesktop.DBus.Properties", "PropertiesChanged", PATH,
                                        None, 0, lambda c, s, p, i, n, params: props.append(params.unpack()))

        def fire_and_wait(pred):
            self.svc.call_soon(self.tokens.watchers[0])
            deadline = time.monotonic() + 3
            while not pred() and time.monotonic() < deadline:
                GLib.MainContext.default().iteration(False)
                time.sleep(0.01)

        self.tokens.account = False
        fire_and_wait(lambda: props)
        self.assertFalse(props[-1][1]["Status"]["account"])
        before = len(self.g.made("GET", "/users/@me/lists"))
        self.tokens.account = True
        fire_and_wait(lambda: len(props) > 1 and len(self.g.made("GET", "/users/@me/lists")) > before)
        self.bus.signal_unsubscribe(sub)
        self.assertTrue(props[-1][1]["Status"]["account"])
        self.assertGreater(len(self.g.made("GET", "/users/@me/lists")), before)

    def test_network_loss_does_nothing(self):
        before = len(self.g.requests)
        self.svc.call_soon(self.network_callbacks[0], False)
        time.sleep(0.5)
        self.assertEqual(len(self.g.requests), before)

    def test_daily_summary(self):
        self.svc_refresh()
        done = threading.Event()
        self.svc.call_soon(lambda: self.svc.run_summary(done.set))
        self.assertTrue(done.wait(5))
        self.assertEqual(self.notes, [("Google Tasks", "1 task today", "https://tasks.google.com/")])
        self.assertTrue(Path(self.tmp.name, "state", "summary.json").exists())
        self.assertEqual(Path(self.tmp.name, "state", "summary.json").stat().st_mode & 0o077, 0)
        self.assertEqual(Path(self.tmp.name, "state").stat().st_mode & 0o077, 0)

    def test_daily_summary_waits_while_offline(self):
        self.svc_refresh()  # cache filled, then the network goes away
        url = self.deps.task_store.api.tasks_base
        self.deps.task_store.api.tasks_base = "http://127.0.0.1:9"
        done = threading.Event()
        with self.assertLogs("omnishell.service", "INFO") as logs:
            self.svc.call_soon(lambda: self.svc.run_summary(done.set))
            self.assertTrue(done.wait(5))
        self.assertIn("deferred", logs.output[0])
        self.assertEqual(self.notes, [], "no summary from a stale cache")
        self.assertFalse(Path(self.tmp.name, "state", "summary.json").exists(), "the day must not be used up")
        self.deps.task_store.api.tasks_base = url
        done = threading.Event()
        self.svc.call_soon(lambda: self.svc.run_summary(done.set))
        self.assertTrue(done.wait(5))
        self.assertEqual(self.notes, [("Google Tasks", "1 task today", "https://tasks.google.com/")])
        self.assertTrue(Path(self.tmp.name, "state", "summary.json").exists())

    def test_failing_summary_refresh_backs_off(self):
        self.deps.summary_hour = 0
        self.g.routes[("GET", "/users/@me/lists")] = (500, {"error": {"message": "boom"}})
        now = [1000.0]
        self.svc._monotonic = lambda: now[0]
        self.svc._summary_running = False

        def tick(advance):
            now[0] += advance
            self.svc._check_summary()
            deadline = time.monotonic() + 5
            while self.svc._summary_running and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertFalse(self.svc._summary_running)
            return len(self.g.made("GET", "/users/@me/lists"))

        self.assertEqual(tick(0), 1)
        self.assertEqual(tick(30), 1)   # the retry timer does not hit the network again
        self.assertEqual(tick(31), 2)   # after the first wait
        self.assertEqual(tick(61), 2)   # the wait doubled
        self.assertEqual(tick(60), 3)
        self.assertEqual(tick(3600), 4)

    def test_unexpected_summary_failure_backs_off_too(self):
        self.deps.summary_hour = 0
        calls = []

        def boom():
            calls.append(1)
            raise RuntimeError("unexpected")

        self.deps.task_store.refresh = boom
        now = [1000.0]
        self.svc._monotonic = lambda: now[0]

        def tick(advance):
            now[0] += advance
            self.svc._check_summary()
            while self.svc._summary_running:
                time.sleep(0.01)
            return len(calls)

        with self.assertLogs("omnishell.service", "ERROR"):  # still logged, with its traceback
            self.assertEqual(tick(0), 1)
        self.assertEqual(tick(10), 1)  # inside the wait: no new attempt
        with self.assertLogs("omnishell.service", "ERROR"):
            self.assertEqual(tick(61), 2)

    def test_summary_wait_is_dropped_when_the_network_returns(self):
        self.deps.summary_hour = 0
        self.g.routes[("GET", "/users/@me/lists")] = (500, {"error": {"message": "boom"}})
        self.svc._monotonic = lambda: 1000.0
        self.svc._summary_running = False
        self.svc._check_summary()
        while self.svc._summary_running:
            time.sleep(0.01)
        self.assertGreater(self.svc._summary_retry_at, 1000.0)
        self.svc._on_network(True)
        self.assertEqual(self.svc._summary_retry_at, 0.0)

    def test_daily_summary_failure_is_logged_and_releases(self):
        Path(self.tmp.name, "state").write_text("not a directory")  # state_dir.mkdir() raises
        done = threading.Event()
        with self.assertLogs("omnishell.service", "ERROR") as logs:
            self.svc.call_soon(lambda: self.svc.run_summary(done.set))
            self.assertTrue(done.wait(5), "done must run even when the job fails")
        self.assertIn("failed", logs.output[0])
        self.assertEqual(self.notes, [], "no notification when the sent state cannot be recorded")

