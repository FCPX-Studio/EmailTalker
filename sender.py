"""
The delivery flow, the same for every email: claim its EmailSend row, send it through Resend, record the outcome.

At-least-once delivery means the same event can come twice: the EmailSend row (unique idempotency key)
stops a second send once the first is recorded, and Resend's Idempotency-Key header (same key, kept 24 hours)
covers a crash between Resend accepting the email and the row being marked sent.
"""
from logger import logger

from repositories import EmailRepository
from resend_api import ResendAPI
from schemas.exceptions import AlreadySentError, PermanentError
from schemas.message import EmailMessage


class EmailSender:
    def __init__(self, emails: EmailRepository, provider: ResendAPI) -> None:
        self.emails = emails
        self.provider = provider

    async def deliver(self, message: EmailMessage) -> bool:
        """
        Send an email once.

        Returns:
            bool: True if it was sent by this call

        Raises:
            Anything that must retry the event (ProviderUnavailableError, ProviderConfigError, DB errors):
            the row stays pending, with the last error
        """
        key = message.idempotency_key
        status = self.emails.claim(key, message.kind, message.order_id)
        if status != "pending":
            logger.info("Skipped %s email %s: already %s", message.kind, key, status)
            return False

        if message.params is None:
            reason = message.skip_reason or "nothing to send"
            self.emails.mark_skipped(key, reason)
            logger.info("Skipped %s email %s: %s", message.kind, key, reason)
            return False

        attempts = self.emails.start_attempt(key, message.recipient)
        if attempts is None:  # handled meanwhile by another consumer
            logger.info("Skipped %s email %s: no longer pending", message.kind, key)
            return False

        try:
            message_id = await self.provider.send(message.params, key)
        except PermanentError as e:
            self.emails.mark_failed(key, str(e))
            logger.warning("Can't send %s email %s, marked failed: %s", message.kind, key, e)
            return False
        except AlreadySentError as e:
            self.emails.mark_sent(key, None, note=f"sent earlier, ID unknown: {e}")
            logger.warning("%s email %s was already sent, marked sent: %s", message.kind, key, e)
            return False
        except Exception as e:
            self._record_error(key, e)
            raise

        self.emails.mark_sent(key, message_id)
        # Never fails the event: the email is sent and recorded
        try:
            logger.email_sent(message.kind, key, attempts)  # type: ignore[attr-defined]
        except Exception:
            logger.warning("Sent log failed for %s", key)
        return True

    def _record_error(self, key: str, error: Exception) -> None:
        """Keep the error on the row, without hiding the original one if the DB fails too"""
        try:
            self.emails.record_error(key, f"{type(error).__name__}: {error}")
        except Exception:
            logger.warning("Could not record the error of %s", key)
