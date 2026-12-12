import pytest
import resend
from resend.exceptions import ResendError

from resend_api import ResendAPI, classify
from schemas.exceptions import AlreadySentError, PermanentError, ProviderConfigError, ProviderUnavailableError


def error(code, error_type: str, message: str = "boom") -> ResendError:
    return ResendError(code=code, error_type=error_type, message=message, suggested_action="")


@pytest.mark.parametrize(
    ("err", "expected"),
    [
        (error(422, "validation_error", "Invalid `to` field. The email address needs to follow..."), PermanentError),
        (error("400", "validation_error", "Invalid `to` field."), PermanentError),
        (error(422, "validation_error", "Invalid `from` field."), ProviderConfigError),
        (error(403, "validation_error", "The fcpxstudio.shop domain is not verified."), ProviderConfigError),
        (error(401, "missing_api_key"), ProviderConfigError),
        (error(403, "invalid_api_key"), ProviderConfigError),
        (error(429, "rate_limit_exceeded"), ProviderUnavailableError),
        (error(429, "daily_quota_exceeded"), ProviderUnavailableError),
        (error(500, "application_error"), ProviderUnavailableError),
        (error(500, "HttpClientError", "Request failed: timeout"), ProviderUnavailableError),
        (error(409, "concurrent_idempotent_requests"), ProviderUnavailableError),
        (error(409, "invalid_idempotent_request"), AlreadySentError),
        (error("weird", "unknown"), ProviderUnavailableError),
    ],
)
def test_classify(err: ResendError, expected: type[Exception]) -> None:
    assert type(classify(err)) is expected


def test_classify_summary_is_short() -> None:
    summary = str(classify(error(422, "validation_error", "Invalid `to` field. " + "x" * 1000)))
    assert summary.startswith("422 validation_error: Invalid `to` field.")
    assert len(summary) == 500


async def test_send_passes_idempotency_key(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = {}

    async def fake_send_async(params, options=None):
        seen.update(params=params, options=options)
        return {"id": "email_123"}

    monkeypatch.setattr(resend.Emails, "send_async", fake_send_async)
    message_id = await ResendAPI("re_test").send({"to": ["a@b.test"]}, "license:order:1")  # type: ignore[typeddict-item]
    assert message_id == "email_123"
    assert seen["options"] == {"idempotency_key": "license:order:1"}


async def test_send_maps_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_send_async(params, options=None):
        raise error(429, "rate_limit_exceeded")

    monkeypatch.setattr(resend.Emails, "send_async", fake_send_async)
    with pytest.raises(ProviderUnavailableError):
        await ResendAPI("re_test").send({"to": ["a@b.test"]}, "license:order:1")  # type: ignore[typeddict-item]
