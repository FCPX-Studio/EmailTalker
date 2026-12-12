"""
Resend, the mail provider: sends one email from the SDK's params, and turns its errors into ours
(see schemas.exceptions for what the listener does with each).
"""
import resend
from resend.exceptions import ResendError
from resend.http_client_httpx import HTTPXClient

from schemas.exceptions import AlreadySentError, PermanentError, ProviderConfigError, ProviderUnavailableError

# EmailSend.error holds at most 500 characters
MAX_ERROR_LENGTH = 500


class ResendAPI:
    """
    Sends emails through the Resend SDK (async, httpx). One instance per process: it configures the
    SDK's module-level API key and HTTP client.
    """

    def __init__(self, api_key: str, timeout_seconds: int = 30) -> None:
        resend.api_key = api_key
        resend.default_async_http_client = HTTPXClient(timeout=timeout_seconds)

    async def send(self, params: resend.Emails.SendParams, idempotency_key: str) -> str:
        """
        Send one email. Resend keeps the idempotency key 24 hours: the same key within that time
        returns the first email instead of sending a second one.

        Args:
            params (resend.Emails.SendParams): from, to, subject, html, text...
            idempotency_key (str): EmailSend.idempotency_key, e.g. "license:order:42"

        Returns:
            str: Resend's email ID (EmailSend.provider_message_id)

        Raises:
            PermanentError: The recipient is refused for good
            AlreadySentError: An email was already accepted under this key, with other params
            ProviderUnavailableError: Retry later (rate limit, quota, 5xx, network)
            ProviderConfigError: Our configuration is wrong (API key, sender, domain), or an unknown refusal
        """
        try:
            response = await resend.Emails.send_async(params, {"idempotency_key": idempotency_key})
        except ResendError as e:
            raise classify(e) from e
        return response["id"]


def classify(error: ResendError) -> Exception:
    """
    Map a Resend error to how the event must be handled. Only an error about the `to` field marks the email
    failed: any other refusal (sender, domain, unknown) is kept retryable, so a configuration mistake never
    drops emails for good.
    """
    status = _status(error.code)
    summary = f"{status} {error.error_type}: {error.message}"[:MAX_ERROR_LENGTH]

    # Same key, other params: the first request was accepted (its reply lost), then the content changed
    if error.error_type == "invalid_idempotent_request":
        return AlreadySentError(summary)
    if status == 429 or status >= 500 or error.error_type == "concurrent_idempotent_requests":
        return ProviderUnavailableError(summary)
    if status in (400, 422) and "`to`" in (error.message or ""):
        return PermanentError(summary)
    return ProviderConfigError(summary)


def _status(code: str | int) -> int:
    """HTTP status of a Resend error, 500 when the SDK gives something else"""
    try:
        return int(code)
    except (TypeError, ValueError):
        return 500
