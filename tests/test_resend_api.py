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


async def test_contact_segment_ids_none_when_contact_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_get_async(audience_id=None, id=None, email=None):
        raise error(404, "not_found", "Contact not found")

    monkeypatch.setattr(resend.Contacts, "get_async", fake_get_async)
    assert await ResendAPI("re_test").contact_segment_ids("a@b.test") is None


async def test_contact_segment_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_get_async(audience_id=None, id=None, email=None):
        return {"id": "ctc_1", "email": email}

    async def fake_list_async(params):
        assert params == {"email": "a@b.test"}
        return {"data": [{"id": "seg_1"}, {"id": "seg_2"}]}

    monkeypatch.setattr(resend.Contacts, "get_async", fake_get_async)
    monkeypatch.setattr(resend.Contacts.Segments, "list_async", fake_list_async)
    assert await ResendAPI("re_test").contact_segment_ids("a@b.test") == {"seg_1", "seg_2"}


async def test_contact_lookup_errors_other_than_404_are_classified(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_get_async(audience_id=None, id=None, email=None):
        raise error(429, "rate_limit_exceeded")

    monkeypatch.setattr(resend.Contacts, "get_async", fake_get_async)
    with pytest.raises(ProviderUnavailableError):
        await ResendAPI("re_test").contact_segment_ids("a@b.test")


async def test_create_contact_params(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    async def fake_create_async(params):
        seen.append(params)
        return {"id": "ctc_1"}

    monkeypatch.setattr(resend.Contacts, "create_async", fake_create_async)
    api = ResendAPI("re_test")
    await api.create_contact("a@b.test", "Jane", None, ["seg_1"])
    assert seen == [{"email": "a@b.test", "unsubscribed": False, "segments": [{"id": "seg_1"}], "first_name": "Jane"}]


async def test_segment_id_found_created_and_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"list": 0, "create": []}

    async def fake_list_async(params=None):
        calls["list"] += 1
        return {
            "data": [
                {"id": "seg_new", "name": "com.fcpx.a", "created_at": "2026-02-01"},
                {"id": "seg_old", "name": "com.fcpx.a", "created_at": "2026-01-01"},
            ]
        }

    async def fake_create_async(params):
        calls["create"].append(params)
        return {"id": f"seg_{params['name']}", "name": params["name"]}

    monkeypatch.setattr(resend.Segments, "list_async", fake_list_async)
    monkeypatch.setattr(resend.Segments, "create_async", fake_create_async)
    api = ResendAPI("re_test")

    assert await api.segment_id("com.fcpx.a") == "seg_old"  # the oldest wins a duplicated name
    assert await api.segment_id("com.fcpx.a") == "seg_old"
    assert calls["list"] == 1

    assert await api.segment_id("com.fcpx.b") == "seg_com.fcpx.b"
    assert await api.segment_id("com.fcpx.b") == "seg_com.fcpx.b"
    assert calls["create"] == [{"name": "com.fcpx.b"}]
    assert calls["list"] == 2  # a miss reloads the list once before creating


async def test_add_to_segment_params(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    async def fake_add_async(params):
        seen.append(params)
        return {"id": "seg_1"}

    monkeypatch.setattr(resend.Contacts.Segments, "add_async", fake_add_async)
    await ResendAPI("re_test").add_to_segment("a@b.test", "seg_1")
    assert seen == [{"email": "a@b.test", "segment_id": "seg_1"}]


async def test_calls_are_spaced_out(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    times = []

    async def fake_send_async(params, options=None):
        times.append(time.monotonic())
        return {"id": "email_1"}

    monkeypatch.setattr(resend.Emails, "send_async", fake_send_async)
    api = ResendAPI("re_test", max_requests_per_second=20)
    for _ in range(3):
        await api.send({"to": ["a@b.test"]}, "k")  # type: ignore[typeddict-item]
    assert times[2] - times[0] >= 0.09


async def test_send_maps_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_send_async(params, options=None):
        raise error(429, "rate_limit_exceeded")

    monkeypatch.setattr(resend.Emails, "send_async", fake_send_async)
    with pytest.raises(ProviderUnavailableError):
        await ResendAPI("re_test").send({"to": ["a@b.test"]}, "license:order:1")  # type: ignore[typeddict-item]
