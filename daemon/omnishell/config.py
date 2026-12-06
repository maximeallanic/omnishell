"""User configuration ($XDG_CONFIG_HOME/omnishell/config.json, default ~/.config/omnishell/config.json)."""
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_MODEL = "ggml-small.bin"

DEFAULTS = {"summary_hour": 9,
            # Whisper model file; empty: $XDG_DATA_HOME/omnishell/models/ggml-small.bin (downloaded by install.sh).
            "whisper_model": "",
            # Language spoken to Whisper (ISO 639-1 code such as "fr", "ja"), or "auto" to detect it each time.
            "whisper_language": "auto",
            # whisper.cpp server program: a name looked up in PATH, or an absolute path.
            "whisper_server": "whisper-server",
            # CPU threads given to whisper-server; 0: chosen from the number of CPUs.
            "whisper_threads": 0,
            # Chromium-family profile folder read by the "Chrome" search group; empty: the first of
            # ~/.config/google-chrome, ~/.config/chromium that exists.
            "chrome_dir": "",
            # dateparser language codes read in task due dates and day searches, on top of the
            # session locale ones (e.g. ["en", "de"]).
            "date_languages": []}


def load_config(path: Path) -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(Path(path).read_text()))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        log.warning("config.json ignored (%s): %s", path, e)
    return cfg


def private_dir(path: Path) -> None:
    """Create path (and its parents) readable by the owner only: tasks, history copies and
    summary state are personal data and must not follow the session umask."""
    Path(path).mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)


def write_private(path: Path, text: str) -> None:
    """Write text to path atomically, with a file only the owner can read."""
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)  # a leftover temp file keeps its old mode otherwise
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, path)


def boottime() -> float:
    """Seconds on a clock that keeps counting while the machine sleeps (time.monotonic does not):
    the one every retry delay is measured on."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)
