import pytest

from events import RetryLater

from schemas.exceptions import AlreadySentError, PermanentError, ProviderConfigError, ProviderUnavailableError
from schemas.message import EmailMessage
from sender import EmailSender

KEY = "license:order:42"


def message(**overrides) -> EmailMessage:
    values = dict(idempotency_key=KEY, kind="license", order_id=42, params={"to": ["jo@example.com"]}, recipient="jo@example.com")
    values.update(overrides)
    return EmailMessage(**values)  # type: ignore[arg-type]


async def test_sends_once(emails, provider) -> None:
    sender = EmailSender(emails, provider)
    assert await sender.deliver(message()) is True
    # The same event delivered again
    assert await sender.deliver(message()) is False

    assert provider.calls == [({"to": ["jo@example.com"]}, KEY)]
    row = emails.rows[KEY]
    assert (row.status, row.attempts, row.provider_message_id, row.recipient) == ("sent", 1, "email_1", "jo@example.com")


async def test_retry_after_transient_error(emails, provider) -> None:
    provider.errors.append(ProviderUnavailableError("429 rate_limit_exceeded: slow down"))
    sender = EmailSender(emails, provider)

    with pytest.raises(RetryLater):
        await sender.deliver(message())
    row = emails.rows[KEY]
    assert (row.status, row.attempts) == ("pending", 1)
    assert row.error is not None and "rate_limit_exceeded" in row.error

    assert await sender.deliver(message()) is True
    assert (row.status, row.attempts) == ("sent", 2)
    # Same key on both calls: Resend dedupes if the first one went through
    assert [key for _, key in provider.calls] == [KEY, KEY]


async def test_config_error_is_retried(emails, provider) -> None:
    provider.errors.append(ProviderConfigError("403 validation_error: domain not verified"))
    with pytest.raises(ProviderConfigError):
        await EmailSender(emails, provider).deliver(message())
    assert emails.rows[KEY].status == "pending"


async def test_permanent_error_marks_failed(emails, provider) -> None:
    provider.errors.append(PermanentError("422 validation_error: Invalid `to` field."))
    sender = EmailSender(emails, provider)
    assert await sender.deliver(message()) is False
    assert emails.rows[KEY].status == "failed"
    # Never retried
    assert await sender.deliver(message()) is False
    assert len(provider.calls) == 1


async def test_already_sent_marks_sent(emails, provider) -> None:
    provider.errors.append(AlreadySentError("409 invalid_idempotent_request"))
    assert await EmailSender(emails, provider).deliver(message()) is False
    row = emails.rows[KEY]
    assert (row.status, row.provider_message_id) == ("sent", None)


async def test_skipped(emails, provider) -> None:
    skip = EmailMessage.skip(KEY, "license", 42, "no active license")
    assert await EmailSender(emails, provider).deliver(skip) is False
    assert (emails.rows[KEY].status, emails.rows[KEY].error) == ("skipped", "no active license")
    assert provider.calls == []
