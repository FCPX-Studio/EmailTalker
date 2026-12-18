"""
Resend, the mail provider: sends one email from the SDK's params, manages the contacts and segments of the
product update broadcasts, and turns its errors into ours (see schemas.exceptions for what the listener does
with each).
"""
import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import resend
from resend.exceptions import ResendError
from resend.http_client_httpx import HTTPXClient

from schemas.exceptions import AlreadySentError, PermanentError, ProviderConfigError, ProviderUnavailableError

# EmailSend.error holds at most 500 characters
MAX_ERROR_LENGTH = 500

T = TypeVar("T")


class ResendAPI:
    """
    Calls Resend through its SDK (async, httpx). One instance per process: it configures the SDK's module-level
    API key and HTTP client, and spaces out every call it makes (Resend rate limits the whole team).
    """

    def __init__(self, api_key: str, timeout_seconds: int = 30, max_requests_per_second: float = 0) -> None:
        """
        Args:
            max_requests_per_second (float): At most this many calls per second, 0 = no limit
        """
        resend.api_key = api_key
        resend.default_async_http_client = HTTPXClient(timeout=timeout_seconds)
        self._interval = 1 / max_requests_per_second if max_requests_per_second > 0 else 0.0
        self._throttle_lock = asyncio.Lock()
        self._next_call = 0.0
        # Segment name -> ID, filled on first use (segment_id)
        self._segments: dict[str, str] = {}
        self._segments_lock = asyncio.Lock()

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
        response = await self._call(lambda: resend.Emails.send_async(params, {"idempotency_key": idempotency_key}))
        return response["id"]

    # ---- Contacts and segments (product update broadcasts) ----
    # Errors: the same as send(), classified by classify()

    async def contact_segment_ids(self, email: str) -> set[str] | None:
        """
        Returns:
            set[str] | None: IDs of the segments the contact is in, None if Resend has no contact with this email
        """
        try:
            await self._call(lambda: resend.Contacts.get_async(email=email), not_found_ok=True)
        except _NotFound:
            return None
        response = await self._call(lambda: resend.Contacts.Segments.list_async({"email": email}))
        return {segment["id"] for segment in response["data"]}

    async def create_contact(
        self, email: str, first_name: str | None, last_name: str | None, segment_ids: list[str]
    ) -> None:
        """Create a contact, subscribed, already in these segments"""
        params: Any = {"email": email, "unsubscribed": False, "segments": [{"id": id} for id in segment_ids]}
        if first_name:
            params["first_name"] = first_name
        if last_name:
            params["last_name"] = last_name
        await self._call(lambda: resend.Contacts.create_async(params))

    async def add_to_segment(self, email: str, segment_id: str) -> None:
        """Add an existing contact to a segment. Its subscription (unsubscribed) is left as it is"""
        await self._call(lambda: resend.Contacts.Segments.add_async({"email": email, "segment_id": segment_id}))

    async def segment_id(self, name: str) -> str:
        """
        ID of the segment with this name, created if Resend has none. Cached: a segment renamed or deleted in the
        dashboard is only seen after a restart (renamed: a new one is created under the old name).
        """
        async with self._segments_lock:
            if name not in self._segments:
                await self._load_segments()
            if name not in self._segments:
                response = await self._call(lambda: resend.Segments.create_async({"name": name}))
                self._segments[name] = response["id"]
            return self._segments[name]

    async def _load_segments(self) -> None:
        """Every segment of the team (list without a limit: Resend returns them all). The oldest wins a name"""
        response = await self._call(lambda: resend.Segments.list_async())
        segments = sorted(response["data"], key=lambda segment: segment.get("created_at") or "")
        loaded: dict[str, str] = {}
        for segment in segments:
            loaded.setdefault(segment["name"], segment["id"])
        self._segments = loaded

    # ---- Every call ----

    async def _call(self, request: Callable[[], Awaitable[T]], not_found_ok: bool = False) -> T:
        """
        Run one SDK call, spaced out from the others

        Raises:
            _NotFound: Resend answered 404 and not_found_ok
            Otherwise classify()'s errors
        """
        await self._throttle()
        try:
            return await request()
        except ResendError as e:
            if not_found_ok and _status(e.code) == 404:
                raise _NotFound() from e
            raise classify(e) from e

    async def _throttle(self) -> None:
        if not self._interval:
            return
        async with self._throttle_lock:
            wait = self._next_call - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_call = time.monotonic() + self._interval


class _NotFound(Exception):
    """Resend answered 404 to a lookup"""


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
