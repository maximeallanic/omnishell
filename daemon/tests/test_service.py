from tests.service_case import *  # noqa: F401,F403
from tests.service_case import ServiceCase


class TestService(ServiceCase):
    def test_search_groups(self):
        r = self.search("github")
        groups = [i["group"] for i in r]
        self.assertEqual(groups, sorted(groups, key=["google", "chrome", "agenda"].index))
        self.assertIn("chrome", groups)
        self.assertEqual(len({i["id"] for i in r}), len(r))
        self.assertEqual(self.search(""), [])
        # No length threshold: a two-character CJK word is a whole query.
        self.assertIn("google:search", [i["id"] for i in self.search("東京")])

    def test_suggestions_off_sends_no_request(self):
        # The real suggestion function, with urlopen wrapped to record the requests to the suggestion service: the
        # switch must stop the request itself, not only hide its answer. Other requests (the fake Google API) go on.
        self.deps.suggest = partial(suggest_module.suggest, hl="fr")
        real_urlopen, sent = suggest_module.urllib.request.urlopen, []

        def urlopen(url, *args, **kwargs):
            if "suggestqueries.google.com" in str(getattr(url, "full_url", url)):
                sent.append(url)
                raise OSError("no network in tests")
            return real_urlopen(url, *args, **kwargs)

        with mock.patch.object(suggest_module.urllib.request, "urlopen", urlopen):
            self.suggestions_on = False
            r = self.search("chat noir")
            self.assertEqual(sent, [])
            self.assertEqual([i["id"] for i in r if i["group"] == "google"], ["google:search", "google:gemini"])
            self.suggestions_on = True  # the same path with the switch on does reach the network
            self.search("chat noir")
            self.assertEqual(len(sent), 1)

    def test_suggestions_off_skips_cached_answers(self):
        self.assertIn("google:sugg:chat noir suggestion", [i["id"] for i in self.search("chat noir")])
        self.suggestions_on = False
        r = self.search("chat noir")
        self.assertEqual([i["id"] for i in r if i["group"] == "google"], ["google:search", "google:gemini"])
        self.search("chat noir et blanc")
        self.assertEqual(self.suggested, ["chat noir"])

    def test_search_concurrent_slow_suggest(self):
        self.suggest_delay = 3
        times, results = [], []

        def one():
            t0 = time.monotonic()
            results.append(self.search("chat noir"))
            times.append(time.monotonic() - t0)

        th = [threading.Thread(target=one) for _ in range(2)]
        th[0].start()
        time.sleep(0.05)
        th[1].start()
        for x in th:
            x.join()
        self.assertTrue(all(t <= 1.6 for t in times), times)
        for r in results:
            self.assertEqual([i["id"] for i in r if i["group"] == "google"], ["google:search", "google:gemini"])

    def test_fast_typing_slow_suggest_latency(self):
        self.suggest_delay = 1.5
        times = []
        lock = threading.Lock()

        def one(q):
            t0 = time.monotonic()
            self.search(q)
            with lock:
                times.append(time.monotonic() - t0)

        th = []
        word = "comment faire un gateau"
        for i in range(4, 16):
            t = threading.Thread(target=one, args=(word[:i],))
            t.start()
            th.append(t)
            time.sleep(0.15)
        for t in th:
            t.join()
        self.assertTrue(all(t <= 1.7 for t in times), [round(t, 2) for t in times])

    def test_activate_setup_without_prior_search(self):
        self.call("Activate", GLib.Variant("(sasa{sv})", ("setup", [], {})))
        self.assertEqual(self.spawned, [["gnome-control-center", "online-accounts"]])

    def test_activate_url_and_new_task(self):
        self.search("github")
        self.call("Activate", GLib.Variant("(sasa{sv})", ("chrome:https://github.com/", ["github"], {"activation-token": GLib.Variant("s", "tok-1")})))
        self.assertEqual(self.opened, ["https://github.com/"])
        self.assertEqual(self.opened_tokens, ["tok-1"])
        self.g.routes[("POST", "/lists/@default/tasks")] = (200, {"id": "n", "title": "pain"})
        got = []
        sub = self.bus.signal_subscribe(BUS_NAME, IFACE, "TasksChanged", PATH, None, 0,
                                        lambda *a: got.append(a))
        self.search("t", "pain", "demain")
        self.call("Activate", GLib.Variant("(sasa{sv})", ("task:new", ["t", "pain", "demain"], {})))
        self.assertEqual(self.g.made("POST", "/lists/@default/tasks")[0]["body"],
                         {"title": "pain", "due": "2026-10-04T00:00:00.000Z"})
        deadline = time.monotonic() + 2
        while not got and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(0.01)
        self.bus.signal_unsubscribe(sub)
        self.assertTrue(got)

    def test_activate_setup(self):
        self.tokens.account = False
        r = self.search("reunion")
        setup = [i for i in r if i["group"] == "agenda"]
        self.assertEqual([(i["id"], i["name"]) for i in setup], [("setup", "Connect your Google account")])
        self.call("Activate", GLib.Variant("(sasa{sv})", ("setup", ["reunion"], {})))
        self.assertEqual(self.spawned, [["gnome-control-center", "online-accounts"]])

    def test_list_and_complete_error_maps(self):
        self.svc_refresh()
        tasks = self.call("ListTasks", None, "(aa{sv})")[0]
        self.assertEqual([(t["id"], t["bucket"]) for t in tasks], [("b", "today")])
        self.g.routes[("PATCH", "/lists/L1/tasks/b")] = (400, {"error": {"message": "boom"}})
        with self.assertRaises(GLib.Error) as cm:
            self.call("CompleteTask", GLib.Variant("(ss)", ("L1", "b")))
        self.assertIn("io.github.maximeallanic.Omnishell.Error.Api", cm.exception.message)
        self.assertNotIn("boom", cm.exception.message)  # the detail is journaled, not shown

    def test_unserializable_result_is_answered_with_an_error(self):
        # A lone surrogate cannot be encoded as a D-Bus string: the reply must still come.
        self.deps.task_store._tasks.append({"id": "x", "list": "L1", "list_title": "", "title": "bad \ud800",
                                            "due": "", "link": ""})
        t0 = time.monotonic()
        with self.assertRaises(GLib.Error) as cm:
            self.call("ListTasks", None, "(aa{sv})", timeout=4000)
        self.assertIn("Failed", cm.exception.message)
        self.assertLess(time.monotonic() - t0, 3)

    def test_add_task(self):
        self.g.routes[("POST", "/lists/@default/tasks")] = (200, {"id": "n", "title": "lait"})
        t = self.call("AddTask", GLib.Variant("(s)", ("lait",)), "(a{sv})")[0]
        self.assertEqual((t["id"], t["title"], t["bucket"]), ("n", "lait", "undated"))

    def test_listen_busy(self):
        out = []
        th = threading.Thread(target=lambda: out.append(self.call("Listen", None, "(s)")))
        th.start()
        time.sleep(0.1)
        with self.assertRaises(GLib.Error) as cm:
            self.call("Listen", None, "(s)")
        self.assertIn("Error.Busy", cm.exception.message)
        th.join()
        self.assertEqual(out, [("bonjour",)])

    def test_listen_error_maps(self):
        self.listener_kw = {"error": CaptureError("gst-resource-error-busy")}
        with self.assertRaises(GLib.Error) as cm:
            self.call("Listen", None, "(s)")
        self.assertIn("Error.AudioCapture", cm.exception.message)
        self.assertNotIn("gst-resource", cm.exception.message)

    def test_listen_factory_failure_is_answered_not_left_pending(self):
        def boom(_on_state):
            raise CaptureError("no microphone")
        self.deps.listener_factory = boom
        t0 = time.monotonic()
        with self.assertRaises(GLib.Error) as cm:
            self.call("Listen", None, "(s)", timeout=5000)
        self.assertLess(time.monotonic() - t0, 3)  # an answer, not the client's 90 s timeout
        self.assertIn("Error.AudioCapture", cm.exception.message)
        self.assertIsNone(self.svc._listener)  # the next Listen is not refused as busy
        self.deps.listener_factory = lambda on_state: StubListener(on_state)
        self.assertEqual(self.call("Listen", None, "(s)"), ("bonjour",))

    def test_summary_runs_on_one_timer_armed_on_its_hour(self):
        from datetime import datetime
        self.deps.summary_hour = 9
        now = datetime(2026, 10, 3, 7, 30)
        self.assertEqual(self.svc._summary_delay(now), 90 * 60)  # not a 60 s poll
        self.svc._summary_retry_at = self.svc._monotonic() + 600
        self.assertEqual(round(self.svc._summary_delay(datetime(2026, 10, 3, 10, 0))), 600)  # after a failure: the wait
        self.svc._summary_retry_at = 0.0
        self.assertEqual(self.svc._summary_delay(datetime(2026, 10, 3, 10, 0)), 1.0)  # due now

    def test_summary_timer_is_single_and_rearmed(self):
        self.svc._timers = True
        done = threading.Event()

        def arm():
            self.svc._arm_summary()
            first = self.svc._summary_src
            self.svc._arm_summary()
            self.assertIsNot(self.svc._summary_src, first)
            self.assertTrue(first.is_destroyed())
            self.assertEqual(len(self.svc._sources), 0)  # no 60 s poll among the repeating sources
            self.svc._summary_running = True
            self.svc._arm_summary()  # a run under way: its end arms again, nothing is stacked
            self.assertFalse(self.svc._summary_src.is_destroyed())
            self.svc._summary_running = False
            done.set()
        self.svc.call_soon(arm)
        self.assertTrue(done.wait(5))
        self.svc._timers = False

    def test_listen_state_signals(self):
        got = []
        sub = self.bus.signal_subscribe(BUS_NAME, IFACE, "ListenState", PATH, None, 0,
                                        lambda c, s, p, i, n, params: got.append(params.unpack()))
        self.call("Listen", None, "(s)")
        deadline = time.monotonic() + 2
        while len(got) < 2 and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(0.01)
        self.bus.signal_unsubscribe(sub)
        self.assertEqual(got[0], ("listening", 0.5))
        self.assertEqual(got[-1], ("idle", 0.0))

    def test_status_property(self):
        v = self.bus.call_sync(BUS_NAME, PATH, "org.freedesktop.DBus.Properties", "Get",
                               GLib.Variant("(ss)", (IFACE, "Status")), GLib.VariantType("(v)"),
                               Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]
        self.assertEqual(set(v), {"account", "online", "whisper_loaded", "multi_list"})

    def test_listen_timeout_property_covers_the_daemon_worst_case(self):
        v = self.bus.call_sync(BUS_NAME, PATH, "org.freedesktop.DBus.Properties", "Get",
                               GLib.Variant("(ss)", (IFACE, "ListenTimeout")), GLib.VariantType("(v)"),
                               Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]
        self.assertEqual(v, LISTEN_TIMEOUT_MS)
        worst_s = (MAX_CAPTURE_MS / 1000 + FIRST_SAMPLE_S + START_TIMEOUT_S + PROBE_TIMEOUT_S
                   + INFERENCE_TIMEOUT_S + KILL_GRACE_S)
        self.assertGreater(v, worst_s * 1000)

