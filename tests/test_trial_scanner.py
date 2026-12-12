import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from events import TrialExpiredEmail
from events.streams import SEND_EMAILS

from repositories import ExpiredTrial
from trial_scanner import TrialScanner

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


class FakeTrials:
    def __init__(self, *results: list[ExpiredTrial] | Exception) -> None:
        self.results = list(results)
        self.calls: list[tuple[datetime, timedelta]] = []

    def expired_trials(self, now: datetime, max_age: timedelta) -> list[ExpiredTrial]:
        self.calls.append((now, max_age))
        result = self.results.pop(0) if self.results else []
        if isinstance(result, Exception):
            raise result
        return result


class FakePublisher:
    def __init__(self) -> None:
        self.published: list[tuple[str, object]] = []

    async def publish(self, stream: str, event: object) -> str:
        self.published.append((stream, event))
        return f"{len(self.published)}-0"


def asked(publisher: FakePublisher) -> list[tuple[str, int, int, int]]:
    """(stream, order_id, user_id, product_id) of each published event (event_id and occurred_at vary)"""
    out = []
    for stream, event in publisher.published:
        assert isinstance(event, TrialExpiredEmail)
        out.append((stream, event.order_id, event.user_id, event.product_id))
    return out


def scanner(trials: FakeTrials, publisher: FakePublisher, **kwargs) -> TrialScanner:
    return TrialScanner(trials, publisher, now=lambda: NOW, **kwargs)  # type: ignore[arg-type]


async def test_scan_asks_one_email_per_expired_trial() -> None:
    trials = FakeTrials([ExpiredTrial(10, 1, 5), ExpiredTrial(11, 2, 5)])
    publisher = FakePublisher()

    count = await scanner(trials, publisher, max_age=timedelta(days=3)).scan()

    assert count == 2
    assert trials.calls == [(NOW, timedelta(days=3))]
    assert asked(publisher) == [(SEND_EMAILS, 10, 1, 5), (SEND_EMAILS, 11, 2, 5)]


async def test_scan_with_nothing_expired() -> None:
    publisher = FakePublisher()
    assert await scanner(FakeTrials([]), publisher).scan() == 0
    assert publisher.published == []


async def test_scan_errors_are_raised() -> None:
    with pytest.raises(RuntimeError):
        await scanner(FakeTrials(RuntimeError("db down")), FakePublisher()).scan()


async def test_run_survives_a_failed_scan() -> None:
    trials = FakeTrials(RuntimeError("db down"), [ExpiredTrial(10, 1, 5)])
    publisher = FakePublisher()
    task = asyncio.create_task(scanner(trials, publisher, interval=timedelta(milliseconds=1)).run())
    try:
        for _ in range(200):
            if publisher.published:
                break
            await asyncio.sleep(0.005)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert len(trials.calls) >= 2
    assert asked(publisher) == [(SEND_EMAILS, 10, 1, 5)]
