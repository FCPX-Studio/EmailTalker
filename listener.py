from logger import logger
from config import settings
from handlers import EmailHandler, build_handlers
from repositories import ContactRepository, EmailRepository
from resend_api import ResendAPI
from segment_sync import SegmentSync
from sender import EmailSender
from trial_scanner import TrialScanner

from events import AddToSegment, EventConsumer, SendEmail, close_redis
from events.streams import ADD_TO_SEGMENT, SEND_EMAILS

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
    Consume emails:send and emails:add_to_segment side by side, until SIGINT/SIGTERM,
    with the trial scanner alongside (TRIAL_EMAILS_ENABLED). Two consumers, so a slow or failing segment sync
    never delays an email: each stream has its own retries and dead letter.
    An infrastructure failure (Redis down...) is not caught: the process exits non-zero and Docker's restart
    policy brings it back.
    """
    handlers = build_handlers()
    provider = ResendAPI(
        settings.RESEND_API_KEY.get_secret_value(),
        timeout_seconds=settings.RESEND_TIMEOUT_SECONDS,
        max_requests_per_second=settings.RESEND_MAX_REQUESTS_PER_SECOND,
    )
    sender = EmailSender(EmailRepository(), provider)
    segment_sync = SegmentSync(ContactRepository(), provider)

    # Clean shutdown on Ctrl+C / `docker stop`. A message interrupted mid-handler
    # stays pending in Redis and is retried, which is fine since every handler is idempotent.
    task = asyncio.current_task()
    assert task is not None  # always set inside asyncio.run()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, task.cancel)

    async def on_email(event: SendEmail) -> None:
        await hot_event(event, handlers, sender)

    async def on_add_to_segment(event: AddToSegment) -> None:
        # Same error policy as hot_event: anything raised is retried, then dead-lettered (emails:add_to_segment:dead)
        await segment_sync(event)

    consumers = [
        asyncio.create_task(EventConsumer(SEND_EMAILS, group="emailtalker").run(on_email)),
        asyncio.create_task(EventConsumer(ADD_TO_SEGMENT, group="emailtalker").run(on_add_to_segment)),
    ]

    # Trial expired emails: the scanner asks for them on emails:send, the consumer above sends them.
    # A scan failure is logged inside the scanner and never stops the consumer
    scanner = asyncio.create_task(TrialScanner().run()) if settings.TRIAL_EMAILS_ENABLED else None

    logger.info("Handling email kinds: %s, and %s", ", ".join(handlers), ADD_TO_SEGMENT)
    background = [*consumers, *([scanner] if scanner is not None else [])]
    try:
        # A consumer that fails (Redis down...) raises here: the others are cancelled below, the process exits
        await asyncio.gather(*consumers)
    except asyncio.CancelledError:
        logger.info("Shutting down")
    finally:
        for running in background:
            running.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        await close_redis()
        close_db()


if __name__ == "__main__":
    asyncio.run(main())
