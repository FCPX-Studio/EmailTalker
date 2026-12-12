from logger import logger
from config import settings
from handlers import EmailHandler, build_handlers
from repositories import EmailRepository
from resend_api import ResendAPI
from sender import EmailSender
from trial_scanner import TrialScanner

from events import EventConsumer, SendEmail, close_redis
from events.streams import SEND_EMAILS

from db import close_db

import asyncio
import signal


class UnknownEmailKind(Exception):
    """The events package knows this kind, but this EmailTalker has no handler for it"""


async def hot_event(event: SendEmail, handlers: dict[str, EmailHandler], sender: EmailSender) -> None:
    """
    Catch an email event, build the email with the handler of its kind, and send it.

    Must be idempotent: the same event can be delivered more than once! EmailSender sends each email once.

    Error policy:
    - Recipient refused for good (PermanentError): handled by EmailSender, EmailSend failed, acked.
    - Anything else is re-raised: EventConsumer retries it later and moves it to `emails:send:dead` after
      5 attempts. Expected waits (events.RetryLater: rate limit, Resend down, missing row) are logged as one
      WARNING line, other failures (bad API key or sender, DB down, unknown kind, bugs...) with their traceback.

    Args:
        event (SendEmail): Any email event (LicenseEmail...)
        handlers (dict[str, EmailHandler]): Email kind -> handler
        sender (EmailSender): Delivers the built email
    """
    handler = handlers.get(event.kind)
    if handler is None:
        # Not acked: replayable once the handler is deployed
        raise UnknownEmailKind(f"No handler for email kind {event.kind!r} ({type(event).__name__})")

    message = await handler(event)
    await sender.deliver(message)


async def main() -> None:
    """
    Consume until SIGINT/SIGTERM, with the trial scanner alongside (TRIAL_EMAILS_ENABLED).
    An infrastructure failure (Redis down...) is not caught:
    the process exits non-zero and Docker's restart policy brings it back.
    """
    handlers = build_handlers()
    sender = EmailSender(
        EmailRepository(),
        ResendAPI(settings.RESEND_API_KEY.get_secret_value(), timeout_seconds=settings.RESEND_TIMEOUT_SECONDS),
    )
    consumer = EventConsumer(SEND_EMAILS, group="emailtalker")

    # Clean shutdown on Ctrl+C / `docker stop`. A message interrupted mid-handler
    # stays pending in Redis and is retried, which is fine since sends are idempotent.
    task = asyncio.current_task()
    assert task is not None  # always set inside asyncio.run()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, task.cancel)

    async def on_event(event: SendEmail) -> None:
        await hot_event(event, handlers, sender)

    # Trial expired emails: the scanner asks for them on emails:send, the consumer below sends them.
    # A scan failure is logged inside the scanner and never stops the consumer
    scanner = asyncio.create_task(TrialScanner().run()) if settings.TRIAL_EMAILS_ENABLED else None

    logger.info("Handling email kinds: %s", ", ".join(handlers))
    try:
        await consumer.run(on_event)
    except asyncio.CancelledError:
        logger.info("Shutting down")
    finally:
        if scanner is not None:
            scanner.cancel()
            await asyncio.gather(scanner, return_exceptions=True)
        await close_redis()
        close_db()


if __name__ == "__main__":
    asyncio.run(main())
