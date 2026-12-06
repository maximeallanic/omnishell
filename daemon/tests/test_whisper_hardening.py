"""What a request does to the whisper-server process (kept alive, secret path, no proxy, stderr kept), not what it returns."""
import os
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from omnishell.whisper import TranscribeError, WhisperServer

TESTS = Path(__file__).parent


class _FakeServerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        tmp = Path(self.tmp.name)
        self.model = tmp / "model.bin"
        self.model.write_bytes(b"")
        self.binary = tmp / "whisper-server"
        self.binary.write_text(f"#!/bin/sh\nexec {sys.executable} {TESTS / 'fake_whisper_server.py'} \"$@\"\n")
        self.binary.chmod(0o755)
        self.log = tmp / "requests.jsonl"
        self.response = tmp / "response.json"
        self.response.write_text('{"text": " ok "}')
        patcher = mock.patch.dict(os.environ, {"FAKE_WHISPER_LOG": str(self.log),
                                               "FAKE_WHISPER_RESPONSE": str(self.response)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = WhisperServer(self.model, language="fr", binary=str(self.binary))
        self.addCleanup(self.server.close)


class TestServerLifetime(_FakeServerCase):
    """Same fake server; checks what a request does to the server process, not what it returns."""

    def test_invalid_utf8_in_the_answer_is_decoded_leniently_and_the_server_lives(self):
        # A Thai or Japanese character cut in two between tokens: e3 81 is the start of a 3-byte sequence.
        self.response.write_bytes(b'{"text": " ab\xe3\x81cd "}')
        self.assertEqual(self.server.transcribe(b"RIFF fake wav"), "ab\ufffdcd")
        self.assertTrue(self.server.running)

    def test_unparseable_answer_is_an_error_but_does_not_kill_the_server(self):
        self.response.write_bytes(b"not json")
        with self.assertRaises(TranscribeError):
            self.server.transcribe(b"RIFF fake wav")
        self.assertTrue(self.server.running)

    def test_idle_timer_of_a_finished_period_leaves_the_server_alone(self):
        self.server.transcribe(b"RIFF fake wav")
        stale = self.server._epoch - 1  # the timer armed before the last request
        self.server._idle(stale)
        self.assertTrue(self.server.running)
        self.server._idle(self.server._epoch)  # the current period's own timer does stop it
        self.assertFalse(self.server.running)



class TestLocalServerHardening(unittest.TestCase):
    """the failure cause is kept, no proxy, a secret inference path, the port held until the Popen."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.model = self.dir / "model.bin"
        self.model.write_bytes(b"")
        self.binary = self.dir / "whisper-server"
        self.binary.write_text(f"#!/bin/sh\nexec {sys.executable} {TESTS / 'fake_whisper_server.py'} \"$@\"\n")
        self.binary.chmod(0o755)
        self.response = self.dir / "response.json"
        self.response.write_text('{"text": " ok "}')
        patcher = mock.patch.dict(os.environ, {"FAKE_WHISPER_LOG": str(self.dir / "log"),
                                               "FAKE_WHISPER_RESPONSE": str(self.response)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def server(self, binary=None):
        server = WhisperServer(self.model, binary=str(binary or self.binary))
        self.addCleanup(server.close)
        return server

    def test_inference_path_is_a_fresh_secret_each_start(self):
        server = self.server()
        self.assertEqual(server.transcribe(b"RIFF fake wav"), "ok")  # the fake answers only on the path it was given
        first = server._path
        self.assertGreaterEqual(len(first), len("/inference-") + 32)
        server._kill()
        server.transcribe(b"RIFF fake wav")
        self.assertNotEqual(server._path, first)

    def test_default_inference_path_does_not_answer(self):
        import urllib.error
        from omnishell import local_http
        server = self.server()
        server.transcribe(b"RIFF fake wav")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            local_http.urlopen(urllib.request.Request(f"http://127.0.0.1:{server.port}/inference", data=b"x"), timeout=3)
        caught.exception.close()
        self.assertEqual(caught.exception.code, 404)

    def test_works_with_a_dead_proxy_in_the_environment(self):
        proxy = {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}
        with mock.patch.dict(os.environ, proxy):
            self.assertEqual(self.server().transcribe(b"RIFF fake wav"), "ok")

    def test_failed_start_leaves_the_servers_own_error_on_stderr(self):
        broken = self.dir / "broken"
        broken.write_text("#!/bin/sh\necho 'whisper_init: failed to load model' >&2\nexit 1\n")
        broken.chmod(0o755)
        read, write = os.pipe()
        saved = os.dup(2)
        os.dup2(write, 2)
        try:
            with self.assertRaises(TranscribeError):
                self.server(broken).transcribe(b"RIFF fake wav")
        finally:
            os.dup2(saved, 2)
            os.close(saved)
            os.close(write)
        self.assertIn(b"failed to load model", os.read(read, 4096))
        os.close(read)

    def test_popen_does_not_discard_stderr(self):
        with mock.patch("omnishell.whisper.subprocess.Popen", side_effect=OSError("no")) as popen:
            with self.assertRaises(TranscribeError):
                self.server().transcribe(b"RIFF fake wav")
        self.assertIsNone(popen.call_args.kwargs["stderr"])

    def test_port_is_held_until_the_popen(self):
        import socket
        from omnishell import whisper
        reservation, port = whisper._reserve_port()
        try:
            probe = socket.socket()
            with self.assertRaises(OSError):
                probe.bind(("127.0.0.1", port))
            probe.close()
        finally:
            reservation.close()


if __name__ == "__main__":
    unittest.main()
