from datetime import UTC, datetime

from events import LicenseEmail

from handlers import LicenseEmailHandler, build_handlers
from repositories import LicenseEmailData, LicenseLine


def line(product: str = "Trim Assist", key: str = "AAAA-BBBB-CCCC-DDDD", **overrides) -> LicenseLine:
    values = dict(
        product_name=product,
        bundle_id=f"com.fcpxstudio.{product.replace(' ', '')}",
        version="1.2.0",
        download_path="trim-assist/Trim Assist 1.2.0.pkg",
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
    # Each path segment percent-encoded, as the website's downloadHref()
    assert "https://downloads.test/trim-assist/Trim%20Assist%201.2.0.pkg" in params["text"]


async def test_license_email_groups_keys_by_product() -> None:
    lines = [
        line("Trim Assist", "AAAA-0000-0000-0001"),
        line("Trim Assist", "AAAA-0000-0000-0002"),
        line("Reel Lab", "BBBB-0000-0000-0001", version=None, download_path=None, license_name="1 year",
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

    handlers = build_handlers(licenses=FakeLicenseRepository(data()), icons=FakeIcons())  # type: ignore[arg-type]
    assert set(handlers) == set(EMAIL_KINDS)


async def test_license_email_shows_icons_that_exist() -> None:
    repo = FakeLicenseRepository(data(line("Trim Assist"), line("Reel Lab", "BBBB-0000-0000-0001")))
    message = await handler(repo, FakeIcons("com.fcpxstudio.ReelLab"))(LicenseEmail(order_id=1, user_license_ids=[1, 2]))  # type: ignore[arg-type]
    assert message.params is not None
    html = message.params["html"]
    assert html.count("<img src=\"https://icons.test/") == 1
    assert "https://icons.test/com.fcpxstudio.ReelLab.png" in html
    assert "icons.test" not in message.params["text"]
