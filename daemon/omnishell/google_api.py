"""Minimal HTTP client for the Google APIs (OAuth token provided by GOA)."""
import email.utils
import json
import socket
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode

from gi.repository import Gio, GLib


class OfflineError(Exception):
    pass


class NoAccountError(Exception):
    pass


QUOTA_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded", "dailyLimitExceeded",
                 "sharingRateLimitExceeded", "RATE_LIMIT_EXCEEDED", "RESOURCE_EXHAUSTED"}
MAX_RETRY_AFTER_S = 3600


_TRANSIENT_DBUS = (Gio.DBusError.TIMED_OUT, Gio.DBusError.NO_REPLY, Gio.DBusError.SERVICE_UNKNOWN,
                   Gio.DBusError.NAME_HAS_NO_OWNER, Gio.DBusError.DISCONNECTED, Gio.DBusError.NO_SERVER)


def goa_error_is_transient(e: GLib.Error) -> bool:
    """A D-Bus delay or an absent goa-daemon, as opposed to GOA answering that the account is
    unusable (org.gnome.OnlineAccounts.Error.*): the first passes, the second needs the user."""
    remote = Gio.DBusError.get_remote_error(e)
    if remote and remote.startswith("org.gnome.OnlineAccounts.Error."):
        return False
    return (e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT)
            or any(e.matches(Gio.DBusError.quark(), code) for code in _TRANSIENT_DBUS))


class ApiError(Exception):
    def __init__(self, status: int, message: str, reason: str = "", retry_after: float | None = None):
        super().__init__(f"{status} {message}")
        self.status = status
        self.message = message
        self.reason = reason
        self.retry_after = retry_after  # seconds Google asked us to wait, if it said so

    @property
    def transient(self) -> bool:
        """True when the same request may succeed later (quota, expired credentials, server
        trouble); False when Google rejected it for good (400, 403 other than quota, 404, 410...)."""
        return (self.status >= 500 or self.status in (401, 408, 429)
                or (self.status == 403 and self.reason in QUOTA_REASONS))


def parse_retry_after(value: str | None) -> float | None:
    """Retry-After is either a number of seconds or an HTTP date."""
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = email.utils.parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError):
            return None
    return min(max(seconds, 0.0), MAX_RETRY_AFTER_S)


class GoogleApi:
    def __init__(self, tokens, tasks_base="https://tasks.googleapis.com/tasks/v1",
                 cal_base="https://www.googleapis.com/calendar/v3", timeout=10):
        self.tokens = tokens
        self.tasks_base = tasks_base
        self.cal_base = cal_base
        self.timeout = timeout

    def get(self, url, params=None):
        return self._request("GET", url + ("?" + urlencode(params) if params else ""))

    def post(self, url, body):
        return self._request("POST", url, body)

    def patch(self, url, body):
        return self._request("PATCH", url, body)

    def _request(self, method, url, body=None, retried=False):
        if not self.tokens.has_account():
            raise NoAccountError()
        try:
            token = self.tokens.token()
        except GLib.Error as e:
            if goa_error_is_transient(e):  # goa-daemon slow or restarting: the account is fine
                raise OfflineError(e.message) from None
            raise NoAccountError(e.message) from None  # GOA refuses: the account must be repaired
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            with e:
                return self._http_error(e, method, url, body, retried)
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
            raise OfflineError(str(e)) from None

    def _http_error(self, e, method, url, body, retried):
        if e.code == 401 and not retried:
            try:
                self.tokens.refresh()
            except GLib.Error as err:
                if goa_error_is_transient(err):
                    raise OfflineError(err.message) from None
                raise NoAccountError(err.message) from None  # GOA refuses the credentials: sign in again
            return self._request(method, url, body, retried=True)
        msg = reason = ""
        try:
            err = json.loads(e.read()).get("error", {})
            msg = err.get("message", "")
            # Two formats: errors[].reason (legacy) and details[].reason (google.rpc.ErrorInfo).
            reasons = [d.get("reason") for d in (err.get("errors") or []) + (err.get("details") or [])
                       if isinstance(d, dict) and d.get("reason")] + [err.get("status") or ""]
            reason = next((r for r in reasons if r in QUOTA_REASONS), reasons[0])
        except (ValueError, AttributeError, TypeError):
            pass
        raise ApiError(e.code, msg or e.reason, reason, parse_retry_after(e.headers.get("Retry-After"))) from None
