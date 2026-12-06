"""Pure-Python rules of the panel: no display needed (unlike test_panel)."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from omnishell_panel.safety import MicGuard, may_open_externally, private_dir, stays_in_panel

HOSTS = {"gemini.google.com", "accounts.google.com"}
STATES = SimpleNamespace(NONE=0, ACTIVE=1, MUTED=2)


class FakeView:
    def __init__(self, state):
        self.state = state
        self.handlers = {}

    def connect(self, _signal, callback):
        self.handlers[len(self.handlers) + 1] = callback
        return len(self.handlers)

    def disconnect(self, handler):
        del self.handlers[handler]

    def start_capture(self):
        """The page starts capturing: the property changes and notifies."""
        self.state = STATES.ACTIVE
        for cb in list(self.handlers.values()):
            cb(self, None)

    def get_microphone_capture_state(self):
        return self.state

    def set_microphone_capture_state(self, state):
        self.state = state


class TestSafety(unittest.TestCase):
    def test_external_opening_is_limited_to_web_and_mail(self):
        for ok in ("https://example.org/a", "http://example.org", "mailto:a@example.org", "HTTPS://EXAMPLE.ORG"):
            self.assertTrue(may_open_externally(ok), ok)
        for no in ("file:///etc/passwd", "steam://run/1", "ssh://host", "vscode://x", "javascript:alert(1)",
                   "data:text/html,x", "", "no-scheme", "http://[bad", "ht\ntp://x", "\x00https://x",
                   "https://x\n", " https://x", "https://a b", "https://x\x7f"):
            self.assertFalse(may_open_externally(no), no)

    def test_file_pages_stay_in_panel_only_in_test_mode(self):
        self.assertTrue(stays_in_panel("file:///t/page.html", "", HOSTS, test=True))
        self.assertFalse(stays_in_panel("file:///etc/passwd", "", HOSTS, test=False))
        self.assertTrue(stays_in_panel("https://gemini.google.com/app", "gemini.google.com", HOSTS, test=False))
        self.assertFalse(stays_in_panel("ssh://gemini.google.com/", "gemini.google.com", HOSTS, test=False))
        self.assertFalse(stays_in_panel("FILE:///etc/passwd", "", HOSTS, test=False))
        self.assertFalse(stays_in_panel("https://example.org/", "example.org", HOSTS, test=False))

    def test_private_dir(self):
        old = os.umask(0o002)
        try:
            with tempfile.TemporaryDirectory() as d:
                p = Path(d, "a", "webkit")
                private_dir(p.parent)
                private_dir(p)
                self.assertEqual(p.stat().st_mode & 0o777, 0o700)
                self.assertEqual(p.parent.stat().st_mode & 0o777, 0o700)
        finally:
            os.umask(old)

    def test_mic_muted_while_hidden_and_restored(self):
        view = FakeView(STATES.ACTIVE)
        g = MicGuard(view, STATES)
        g.hide()
        self.assertEqual(view.state, STATES.MUTED)
        g.show()
        self.assertEqual(view.state, STATES.ACTIVE)

    def test_capture_started_while_hidden_is_muted(self):
        view = FakeView(STATES.NONE)
        g = MicGuard(view, STATES)
        g.hide()
        view.start_capture()
        self.assertEqual(view.state, STATES.MUTED)
        g.show()
        self.assertEqual((view.state, view.handlers), (STATES.ACTIVE, {}))

    def test_capture_while_shown_is_left_alone(self):
        view = FakeView(STATES.NONE)
        g = MicGuard(view, STATES)
        g.hide()
        g.show()
        view.start_capture()
        self.assertEqual(view.state, STATES.ACTIVE)

    def test_mic_not_touched_when_not_capturing_or_muted_by_the_user(self):
        for state in (STATES.NONE, STATES.MUTED):
            view = FakeView(state)
            g = MicGuard(view, STATES)
            g.hide()
            g.show()
            self.assertEqual(view.state, state)


if __name__ == "__main__":
    unittest.main()
