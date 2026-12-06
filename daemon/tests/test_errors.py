import unittest

from omnishell import errors
from omnishell.google_api import ApiError, NoAccountError, OfflineError
from omnishell.voice import CaptureError
from omnishell.whisper import TranscribeError


class UserMessageTest(unittest.TestCase):
    def setUp(self):
        # Every sentence goes through gettext: a marker translation proves none is returned raw.
        self._orig = errors._
        errors._ = lambda msgid: f"<{msgid}>"

    def tearDown(self):
        errors._ = self._orig

    def msg(self, e, name="X"):
        return errors.user_message(e, name)

    def test_technical_detail_never_reaches_the_person(self):
        for e in (OfflineError("[Errno -2] Name or service not known"), CaptureError("gst-resource-error-busy"),
                  TranscribeError("whisper-server did not start"), ApiError(400, "Invalid value at 'task.title'"),
                  NoAccountError("org.gnome.OnlineAccounts.Error.NotAuthorized"), RuntimeError("boom")):
            m = self.msg(e)
            self.assertTrue(m.startswith("<") and m.endswith(">"), m)
            self.assertNotIn(str(e), m)

    def test_api_errors_by_kind(self):
        for e in (ApiError(429, "x"), ApiError(403, "x", "rateLimitExceeded"), ApiError(503, "x")):
            self.assertIn("busy", self.msg(e))
        for e in (ApiError(401, "x"), ApiError(403, "x", "forbidden")):
            self.assertIn("refused", self.msg(e))
        self.assertIn("no longer exists", self.msg(ApiError(404, "x")))
        self.assertIn("could not process", self.msg(ApiError(400, "x")))

    def test_other_kinds(self):
        self.assertIn("offline", self.msg(OfflineError("x")))
        self.assertIn("Connect your Google account", self.msg(NoAccountError("x")))
        self.assertIn("Microphone", self.msg(CaptureError("x")))
        self.assertIn("Transcription failed", self.msg(TranscribeError("x")))
        self.assertIn("Something went wrong", self.msg(RuntimeError(), "Busy"))
