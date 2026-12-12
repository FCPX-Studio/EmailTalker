import os

# config.settings is built at import time and requires these. MQTT off: tests never reach a broker
os.environ.setdefault("RESEND_API_KEY", "re_test")
os.environ.setdefault("EMAIL_FROM", "FCPX Studio <licenses@fcpxstudio.test>")
os.environ.setdefault("DOWNLOAD_STORAGE_BASE_URL", "https://downloads.test/")
os.environ.setdefault("LOG_SERVICE", "emailtalker")
os.environ.setdefault("MQTT_ENABLED", "false")

from dataclasses import dataclass, field  # noqa: E402
from typing import Any  # noqa: E402

import pytest  # noqa: E402


@dataclass
class Row:
    kind: str
    order_id: int | None
    status: str = "pending"
    attempts: int = 0
    recipient: str | None = None
    provider_message_id: str | None = None
    error: str | None = None


@dataclass
class FakeEmailRepository:
    """In-memory EmailRepository: same rules (only a pending row changes)"""

    rows: dict[str, Row] = field(default_factory=dict)

    def claim(self, key: str, kind: str, order_id: int | None) -> str:
        return self.rows.setdefault(key, Row(kind, order_id)).status

    def start_attempt(self, key: str, recipient: str | None) -> int | None:
        row = self.rows[key]
        if row.status != "pending":
            return None
        row.attempts += 1
        row.recipient = recipient
        return row.attempts

    def _finish(self, key: str, status: str, **values: Any) -> None:
        row = self.rows[key]
        if row.status == "pending":
            row.status = status
            for name, value in values.items():
                setattr(row, name, value)

    def mark_sent(self, key: str, provider_message_id: str | None, note: str | None = None) -> None:
        self._finish(key, "sent", provider_message_id=provider_message_id, error=note)

    def mark_failed(self, key: str, error: str) -> None:
        self._finish(key, "failed", error=error)

    def mark_skipped(self, key: str, reason: str) -> None:
        self._finish(key, "skipped", error=reason)

    def record_error(self, key: str, error: str) -> None:
        if self.rows[key].status == "pending":
            self.rows[key].error = error


@dataclass
class FakeProvider:
    """ResendAPI stand-in: returns an ID, or raises the queued errors first"""

    errors: list[Exception] = field(default_factory=list)
    calls: list[tuple[dict, str]] = field(default_factory=list)

    async def send(self, params: dict, idempotency_key: str) -> str:
        self.calls.append((params, idempotency_key))
        if self.errors:
            raise self.errors.pop(0)
        return f"email_{len(self.calls)}"


@pytest.fixture
def emails() -> FakeEmailRepository:
    return FakeEmailRepository()


@pytest.fixture
def provider() -> FakeProvider:
    return FakeProvider()
