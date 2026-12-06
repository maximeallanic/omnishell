"""whisper-server (whisper.cpp) as a child process, started on demand, stopped after inactivity."""
import io
import json
import logging
import math
import os
import secrets
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path

from . import local_http

log = logging.getLogger(__name__)

START_TIMEOUT_S = 10  # a freshly spawned whisper-server must answer within this
PROBE_TIMEOUT_S = 1  # one readiness probe; the last one may start just before START_TIMEOUT_S
KILL_GRACE_S = 3  # SIGTERM → wait before SIGKILL
INFERENCE_TIMEOUT_S = 60
# Worst case of transcribe(): a cold start that only just succeeds, then an inference that times out
# and kills the server. Listen's client timeout is derived from it (service.LISTEN_TIMEOUT_MS).
TRANSCRIBE_BUDGET_S = START_TIMEOUT_S + PROBE_TIMEOUT_S + INFERENCE_TIMEOUT_S + KILL_GRACE_S


class TranscribeError(Exception):
    pass


def wav_duration(wav_bytes: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav_bytes)) as w:
            return w.getnframes() / w.getframerate()
    except (wave.Error, EOFError):
        return 30.0


def audio_ctx_for(duration_s: float) -> int:
    """Whisper audio context (1500 = 30 s) fitted to the real duration: encoding is ~4x faster."""
    return min(1500, max(512, math.ceil(duration_s * 50) + 250))


def default_threads() -> int:
    """CPU threads for whisper-server: every CPU up to 8 (more brings little to the small model)."""
    return max(1, min(8, os.cpu_count() or 4))


def _reserve_port() -> tuple[socket.socket, int]:
    """A free loopback port, held by the returned socket: the caller closes it just before the server binds the port."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    return s, s.getsockname()[1]


class WhisperServer:
    def __init__(self, model: Path, language="auto", idle_s=900, binary="whisper-server", threads=0):
        self.model = Path(os.path.expanduser(str(model)))
        self.language = language
        self.idle_s = idle_s
        self.binary = binary
        self.threads = threads or default_threads()
        self.proc = None
        self.port = None
        self._path = None  # secret inference path of the running server (see _start)
        self._lock = threading.Lock()
        self._timer = None
        self._epoch = 0  # bumped under the lock by every request; an idle timer only stops the server it was armed for

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _start(self):
        if not self.model.exists():
            raise TranscribeError(f"model missing: {self.model}")
        # whisper-server has no API key: the secret is the inference path, so that another local process (or a web
        # page scanning loopback ports) that finds the port cannot send it audio. Its output goes to the journal of the
        # unit (stderr inherited) so that a failed start leaves its cause; stdout stays out of it.
        reservation, self.port = _reserve_port()
        self._path = f"/inference-{secrets.token_urlsafe(24)}"
        try:
            reservation.close()  # as late as possible: the port is held until the line before the Popen
            self.proc = subprocess.Popen(
                [self.binary, "-m", str(self.model), "--host", "127.0.0.1", "--port", str(self.port),
                 "--inference-path", self._path, "-l", self.language, "-t", str(self.threads)],
                stdout=subprocess.DEVNULL, stderr=None)
        except OSError as e:
            raise TranscribeError(str(e)) from None
        deadline = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                break
            try:
                with local_http.urlopen(f"http://127.0.0.1:{self.port}/", timeout=PROBE_TIMEOUT_S) as r:
                    if r.status == 200:
                        return
            except (urllib.error.URLError, OSError):
                time.sleep(0.2)
        self._kill()
        raise TranscribeError("whisper-server did not start")

    def _kill(self):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(KILL_GRACE_S)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()

    def _arm_idle(self):
        """Called with the lock held, once a request is over."""
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(self.idle_s, self._idle, args=(self._epoch,))
        self._timer.daemon = True
        self._timer.start()

    def _idle(self, epoch):
        # Timer.cancel() does not stop a timer that has already fired and is waiting for the lock behind a
        # request: the epoch tells that this timer belongs to a period that request has ended.
        with self._lock:
            if epoch == self._epoch:
                self._kill()

    def _inference(self, wav_bytes: bytes, fields: tuple, timeout: float) -> dict:
        """POST wav_bytes and the form fields to the secret inference path, starting the server if needed."""
        with self._lock:
            self._epoch += 1
            if self._timer:
                self._timer.cancel()
            if not self.running:
                self._start()
            boundary = uuid.uuid4().hex
            parts = []
            for name, value in fields:
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                             f"{value}\r\n".encode())
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
                         f"Content-Type: audio/wav\r\n\r\n".encode() + wav_bytes + b"\r\n")
            parts.append(f"--{boundary}--\r\n".encode())
            req = urllib.request.Request(f"http://127.0.0.1:{self.port}{self._path}", data=b"".join(parts),
                                         headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
            try:
                try:
                    with local_http.urlopen(req, timeout=timeout) as r:
                        raw = r.read()
                except (urllib.error.URLError, OSError) as e:  # transport failure or timeout: the server is suspect
                    self._kill()
                    raise TranscribeError(str(e)) from None
                # whisper.cpp may cut a multi-byte character (CJK, Arabic, emoji) between two tokens, so its JSON can
                # hold an invalid UTF-8 sequence: a healthy server, decoded leniently, never killed for it.
                try:
                    return json.loads(raw.decode("utf-8", errors="replace"))
                except ValueError as e:
                    raise TranscribeError(f"unreadable whisper-server answer: {e}") from None
            finally:
                self._arm_idle()

    def transcribe(self, wav_bytes: bytes) -> str:
        fields = (("response_format", "json"), ("temperature", "0"),
                  ("audio_ctx", str(audio_ctx_for(wav_duration(wav_bytes)))))
        text = self._inference(wav_bytes, fields, timeout=INFERENCE_TIMEOUT_S).get("text", "")
        return " ".join(text.split())

    def close(self):
        if self._timer:
            self._timer.cancel()
        with self._lock:
            self._kill()
