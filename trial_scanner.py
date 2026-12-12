"""
Trial expired emails: finds the trials that just ended and asks for their email on emails:send, where this
same EmailTalker's consumer sends it (TrialExpiredEmailHandler). Going through the stream gives these emails
the same retries, dead letter and idempotency as every other email.

Runs at startup, then every TRIAL_SCAN_INTERVAL_HOURS. No fixed time of day: each scan takes every trial that
ended in the last TRIAL_EXPIRED_MAX_AGE_DAYS without an email yet, so a restart or a missed scan loses nothing,
and a scan that runs twice sends nothing twice (the EmailSend key, one per customer and product).
"""
import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from events import EventPublisher, TrialExpiredEmail
from events.streams import SEND_EMAILS
from logger import logger

from config import settings
from repositories import TrialRepository


class TrialScanner:
    def __init__(
        self,
        trials: TrialRepository | None = None,
        publisher: EventPublisher | None = None,
        interval: timedelta | None = None,
        max_age: timedelta | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.trials = trials or TrialRepository()
        self.publisher = publisher or EventPublisher()
        self.interval = interval or timedelta(hours=settings.TRIAL_SCAN_INTERVAL_HOURS)
        self.max_age = max_age or timedelta(days=settings.TRIAL_EXPIRED_MAX_AGE_DAYS)
        self.now = now

    async def scan(self) -> int:
        """
        Ask for the email of every trial that ended and has none yet.

        Returns:
            int: Emails asked

        Raises:
            DB or Redis errors: the next scan tries again (an email already asked is sent once anyway)
        """
        # Sync DB call (like the repositories of the handlers): blocks the loop for one short query
        expired = self.trials.expired_trials(self.now(), self.max_age)
        for trial in expired:
            await self.publisher.publish(
                SEND_EMAILS,
                TrialExpiredEmail(order_id=trial.order_id, user_id=trial.user_id, product_id=trial.product_id),
            )
        if expired:
            logger.info("Trial scan: %d trial expired email(s) asked", len(expired))
        return len(expired)

    async def run(self) -> None:
        """Scan forever until cancelled. A failed scan is logged and doesn't stop the service"""
        logger.info(
            "Trial scanner: every %s, trials ended in the last %s", self.interval, self.max_age
        )
        while True:
            try:
                await self.scan()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Trial scan failed, next one in %s", self.interval)
            await asyncio.sleep(self.interval.total_seconds())
