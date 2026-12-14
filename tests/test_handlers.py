from datetime import UTC, datetime

from events import LicenseEmail, TrialExpiredEmail

from handlers import LicenseEmailHandler, TrialExpiredEmailHandler, build_handlers
from repositories import LicenseEmailData, LicenseLine, TrialEmailData


def line(product: str = "Trim Assist", key: str = "AAAA-BBBB-CCCC-DDDD", **overrides) -> LicenseLine:
    values = dict(
        product_name=product,
        bundle_id=f"com.fcpxstudio.{product.replace(' ', '')}",
        version="1.2.0",
        download_url="https://downloads.test/trim-assist/Trim%20Assist%201.2.0.pkg",
        license_name="Lifetime",
        license_key=key,
        activation_seats=2,
        expires_at=None,
    )
    values.update(overrides)
    return LicenseLine(**values)


class FakeLicenseRepository:
    def __init__(self, data: LicenseEmailData) -> None:
        self.data = data
        self.calls: list[tuple[int, list[int]]] = []

    def license_email_data(self, order_id: int, user_license_ids: list[int]) -> LicenseEmailData:
        self.calls.append((order_id, user_license_ids))
        return self.data


class FakeIcons:
    """ProductIcons stand-in: icons for the given bundle IDs only"""

    def __init__(self, *with_icon: str) -> None:
        self.with_icon = set(with_icon)

    async def urls(self, bundle_ids: list[str]) -> dict[str, str | None]:
        return {b: (f"https://icons.test/{b}.png" if b in self.with_icon else None) for b in bundle_ids}

    async def url(self, bundle_id: str) -> str | None:
        return (await self.urls([bundle_id]))[bundle_id]


def handler(repo: FakeLicenseRepository, icons: FakeIcons | None = None) -> LicenseEmailHandler:
    return LicenseEmailHandler(repo, icons or FakeIcons())  # type: ignore[arg-type]


def data(*licenses: LicenseLine, name: str | None = "Jo Doe") -> LicenseEmailData:
    return LicenseEmailData(paddle_order_id="txn_1", recipient="jo@example.com", customer_name=name, licenses=list(licenses))


async def test_license_email() -> None:
    repo = FakeLicenseRepository(data(line()))
    message = await handler(repo)(LicenseEmail(order_id=42, user_license_ids=[7]))  # type: ignore[arg-type]

    assert repo.calls == [(42, [7])]
    assert message.idempotency_key == "license:order:42"
    assert (message.kind, message.order_id, message.recipient) == ("license", 42, "jo@example.com")
    params = message.params
    assert params is not None
    assert params["to"] == ["jo@example.com"]
    assert params["from"] == "FCPX Studio <licenses@fcpxstudio.test>"
    assert params["reply_to"] == "contact@fcpxstudio.shop"
    assert params["subject"] == "Your FCPX Studio license key"
    assert params["tags"] == [{"name": "kind", "value": "license"}]
    for body in (params["html"], params["text"]):
        assert "AAAA-BBBB-CCCC-DDDD" in body
        assert "Hi Jo," in body
        assert "txn_1" in body
        assert "Trim Assist" in body and "1.2.0" in body
        assert "2 machines" in body
    # The stored ProductVersion.download_url, linked as is
    assert "https://downloads.test/trim-assist/Trim%20Assist%201.2.0.pkg" in params["text"]
    assert 'href="https://downloads.test/trim-assist/Trim%20Assist%201.2.0.pkg"' in params["html"]


async def test_license_email_groups_keys_by_product() -> None:
    lines = [
        line("Trim Assist", "AAAA-0000-0000-0001"),
        line("Trim Assist", "AAAA-0000-0000-0002"),
        line("Reel Lab", "BBBB-0000-0000-0001", version=None, download_url=None, license_name="1 year",
             activation_seats=1, expires_at=datetime(2027, 12, 12, tzinfo=UTC)),
    ]
    message = await handler(FakeLicenseRepository(data(*lines)))(LicenseEmail(order_id=1, user_license_ids=[1, 2, 3]))  # type: ignore[arg-type]
    params = message.params
    assert params is not None
    text = params["text"]
    assert params["subject"] == "Your FCPX Studio license keys"
    assert text.count("Trim Assist") == 1
    assert text.count("Download:") == 1  # Reel Lab has no version yet
    assert "1 machine · valid until December 12, 2027" in text


async def test_license_email_escapes_html() -> None:
    repo = FakeLicenseRepository(data(line("<b>Evil</b>"), name="<script>"))
    message = await handler(repo)(LicenseEmail(order_id=1, user_license_ids=[1]))  # type: ignore[arg-type]
    assert message.params is not None
    html = message.params["html"]
    assert "<b>Evil</b>" not in html and "&lt;b&gt;Evil&lt;/b&gt;" in html
    assert "<script>" not in html


async def test_license_email_without_name() -> None:
    message = await handler(FakeLicenseRepository(data(line(), name="  ")))(LicenseEmail(order_id=1, user_license_ids=[1]))  # type: ignore[arg-type]
    assert message.params is not None
    assert "Hi," in message.params["text"]


async def test_license_email_skipped_without_active_license() -> None:
    message = await handler(FakeLicenseRepository(data()))(LicenseEmail(order_id=5, user_license_ids=[1]))  # type: ignore[arg-type]
    assert message.params is None
    assert message.idempotency_key == "license:order:5"
    assert message.skip_reason


def test_build_handlers_covers_every_kind() -> None:
    from db.models import EMAIL_KINDS

    handlers = build_handlers(
        licenses=FakeLicenseRepository(data()), icons=FakeIcons(), trials=FakeTrialRepository(trial_data())  # type: ignore[arg-type]
    )
    assert set(handlers) == set(EMAIL_KINDS)


async def test_license_email_shows_icons_that_exist() -> None:
    repo = FakeLicenseRepository(data(line("Trim Assist"), line("Reel Lab", "BBBB-0000-0000-0001")))
    message = await handler(repo, FakeIcons("com.fcpxstudio.ReelLab"))(LicenseEmail(order_id=1, user_license_ids=[1, 2]))  # type: ignore[arg-type]
    assert message.params is not None
    html = message.params["html"]
    assert html.count("<img src=\"https://icons.test/") == 1
    assert "https://icons.test/com.fcpxstudio.ReelLab.png" in html
    assert "icons.test" not in message.params["text"]


# --- trial_expired ---------------------------------------------------------------------------------------------


def trial_data(**overrides) -> TrialEmailData:
    values = dict(
        recipient="jo@example.com",
        customer_name="Jo Doe",
        product_name="Trim Assist",
        bundle_id="com.fcpxstudio.TrimAssist",
        purchased=False,
        for_sale=True,
    )
    values.update(overrides)
    return TrialEmailData(**values)


class FakeTrialRepository:
    def __init__(self, data: TrialEmailData) -> None:
        self.data = data
        self.calls: list[tuple[int, int]] = []

    def trial_email_data(self, user_id: int, product_id: int) -> TrialEmailData:
        self.calls.append((user_id, product_id))
        return self.data


TRIAL_EVENT = TrialExpiredEmail(order_id=9, user_id=3, product_id=5)


async def test_trial_expired_email() -> None:
    repo = FakeTrialRepository(trial_data())
    icons = FakeIcons("com.fcpxstudio.TrimAssist")
    message = await TrialExpiredEmailHandler(repo, icons)(TRIAL_EVENT)  # type: ignore[arg-type]

    assert repo.calls == [(3, 5)]
    assert message.idempotency_key == "trial_expired:user:3:product:5"
    assert (message.kind, message.order_id, message.recipient) == ("trial_expired", 9, "jo@example.com")
    params = message.params
    assert params is not None
    assert params["to"] == ["jo@example.com"]
    assert params["reply_to"] == "contact@fcpxstudio.shop"
    assert params["subject"] == "Your Trim Assist trial has ended"
    assert params["tags"] == [{"name": "kind", "value": "trial_expired"}]
    buy_url = (
        "https://fcpxstudio.shop/go/com.fcpxstudio.TrimAssist"
        "?utm_source=email&amp;utm_medium=email&amp;utm_campaign=trial_expired"
    )
    assert buy_url in params["html"]
    assert buy_url.replace("&amp;", "&") in params["text"]
    assert "https://icons.test/com.fcpxstudio.TrimAssist.png" in params["html"]
    for body in (params["html"], params["text"]):
        assert "Hi Jo," in body
        assert "Trim Assist" in body


async def test_trial_expired_email_escapes_html() -> None:
    repo = FakeTrialRepository(trial_data(product_name="<b>Tool</b>", customer_name="<i>Jo</i>"))
    message = await TrialExpiredEmailHandler(repo, FakeIcons())(TRIAL_EVENT)  # type: ignore[arg-type]
    assert message.params is not None
    assert "<b>Tool</b>" not in message.params["html"] and "&lt;b&gt;Tool&lt;/b&gt;" in message.params["html"]
    assert "<i>Jo</i>" not in message.params["html"]


async def test_trial_expired_email_skipped_when_purchased() -> None:
    repo = FakeTrialRepository(trial_data(purchased=True))
    message = await TrialExpiredEmailHandler(repo, FakeIcons())(TRIAL_EVENT)  # type: ignore[arg-type]
    assert message.params is None
    assert message.idempotency_key == "trial_expired:user:3:product:5"
    assert message.skip_reason and "bought" in message.skip_reason


async def test_trial_expired_email_skipped_when_not_for_sale() -> None:
    repo = FakeTrialRepository(trial_data(for_sale=False))
    message = await TrialExpiredEmailHandler(repo, FakeIcons())(TRIAL_EVENT)  # type: ignore[arg-type]
    assert message.params is None
    assert message.skip_reason and "no longer sold" in message.skip_reason
