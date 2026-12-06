"""Pure rules of the panel (no GTK, no WebKit): what a page may open, what stays private, the mic at hide."""
import os
from pathlib import Path
from urllib.parse import urlsplit

# The Gemini page is content an injected prompt can influence: what it asks the desktop to open is
# limited to web and mail links, never another program (ssh:, steam:, vscode:...) or a local file.
EXTERNAL_SCHEMES = frozenset({"http", "https", "mailto"})


def scheme(uri: str) -> str:
    try:
        return urlsplit((uri or "").strip()).scheme.lower()
    except ValueError:
        return ""


def may_open_externally(uri: str) -> bool:
    uri = uri or ""
    # A control character or a space can hide a scheme from this check and not from the program that opens it.
    if any(ord(c) <= 0x20 or ord(c) == 0x7F for c in uri):
        return False
    return scheme(uri) in EXTERNAL_SCHEMES


def stays_in_panel(uri: str, host: str, panel_hosts, test: bool) -> bool:
    """Navigation the panel itself performs; file: pages exist only for the tests."""
    sch = scheme(uri)
    if sch == "file":
        return test
    return sch in ("http", "https") and host in panel_hosts


def private_dir(path: Path) -> None:
    """Create path readable by its owner only (the cookie jar lives below it)."""
    Path(path).mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)


class MicGuard:
    """Keeps the page's microphone muted while the panel is hidden, and gives it back when shown.

    A hidden panel keeps its page alive: a Gemini Live session would go on listening unseen, whether
    its capture started before the panel was hidden or while it stays hidden (the state change is
    watched). Only a capture that was active is muted (and restored): a mute the user chose is left alone.
    """

    def __init__(self, view, states):
        self.view, self.states = view, states  # states: object with ACTIVE and MUTED (WebKit.MediaCaptureState)
        self._muted_by_us = False
        self._handler = None  # connected only while hidden

    def hide(self) -> None:
        if self._handler is None:
            self._handler = self.view.connect("notify::microphone-capture-state", self._changed)
        self._mute_if_active()

    def show(self) -> None:
        if self._handler is not None:
            self.view.disconnect(self._handler)
            self._handler = None
        if self._muted_by_us:
            self._muted_by_us = False
            self.view.set_microphone_capture_state(self.states.ACTIVE)

    def _changed(self, *_args) -> None:
        self._mute_if_active()

    def _mute_if_active(self) -> None:
        if self.view.get_microphone_capture_state() == self.states.ACTIVE:
            self.view.set_microphone_capture_state(self.states.MUTED)
            self._muted_by_us = True
