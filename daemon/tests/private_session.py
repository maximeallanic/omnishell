"""A private HOME and XDG_* for a test that starts a D-Bus bus in-process (Gio.TestDBus).

A dconf-service activated on a test bus inherits the environment of the test: started with the real HOME, it writes the
real ~/.config/dconf/user. A test that starts a bus enters a private environment first and leaves it afterwards.
"""
import os
import shutil
import tempfile
from pathlib import Path


def enter_private_environ():
    """Switches os.environ to a private HOME and XDG_* under a new temporary folder; returns a token for leave_private_environ."""
    root = Path(tempfile.mkdtemp(prefix="omnishell-test-"))
    saved = dict(os.environ)
    home = root / "home"
    for sub in (".config", ".local/share", ".cache", "run"):
        (home / sub if sub != "run" else root / sub).mkdir(parents=True, exist_ok=True)
    (root / "run").chmod(0o700)
    for key in ("DCONF_PROFILE", "DBUS_SESSION_BUS_ADDRESS"):
        os.environ.pop(key, None)
    os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(home / ".local/share"),
                      XDG_CACHE_HOME=str(home / ".cache"), XDG_RUNTIME_DIR=str(root / "run"))
    return root, saved


def leave_private_environ(token):
    root, saved = token
    os.environ.clear()
    os.environ.update(saved)
    shutil.rmtree(root, ignore_errors=True)
