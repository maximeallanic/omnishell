"""What the user is told when a D-Bus call fails.

The exceptions carry the technical detail (an HTTP status, a GStreamer message, an errno text): it goes to the journal.
The message that crosses D-Bus, and that the Shell shows in a notification, is a translated sentence chosen by the kind
of failure, never the raw text of the exception, which is in no particular language and means nothing to the person.
"""
from .google_api import QUOTA_REASONS, ApiError, NoAccountError, OfflineError
from .i18n import _
from .voice import CaptureError
from .whisper import TranscribeError


def _api_message(e: ApiError) -> str:
    if e.status in (429, 408) or e.status >= 500 or e.reason in QUOTA_REASONS:
        return _("Google is busy or slow to answer. Try again in a moment.")
    if e.status in (401, 403):
        return _("Google refused the request. Sign in to your Google account again.")
    if e.status in (404, 410):
        return _("This item no longer exists on Google.")
    return _("Google could not process the request.")


def user_message(e: Exception, name: str) -> str:
    """Translated sentence for the exception e, whose D-Bus error name suffix is name (service.ERRORS)."""
    if isinstance(e, ApiError):
        return _api_message(e)
    if isinstance(e, OfflineError):
        return _("You appear to be offline. Try again when the connection is back.")
    if isinstance(e, NoAccountError):
        return _("Connect your Google account")
    if isinstance(e, CaptureError):
        return _("Microphone unavailable")
    if isinstance(e, TranscribeError):
        return _("Transcription failed")
    return _("Something went wrong. Try again.")
