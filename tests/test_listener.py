import pytest

from events import LicenseEmail

from listener import UnknownEmailKind, hot_event
from schemas.message import EmailMessage
from sender import EmailSender


async def test_dispatches_by_kind(emails, provider) -> None:
    seen = []

    async def handle(event: LicenseEmail) -> EmailMessage:
        seen.append(event)
        return EmailMessage("license:order:1", "license", 1, params={"to": ["a@b.test"]}, recipient="a@b.test")  # type: ignore[arg-type]

    event = LicenseEmail(order_id=1, user_license_ids=[1])
    await hot_event(event, {"license": handle}, EmailSender(emails, provider))  # type: ignore[arg-type]
    assert seen == [event]
    assert emails.rows["license:order:1"].status == "sent"


async def test_unknown_kind_is_not_acked(emails, provider) -> None:
    with pytest.raises(UnknownEmailKind):
        await hot_event(LicenseEmail(order_id=1, user_license_ids=[1]), {}, EmailSender(emails, provider))  # type: ignore[arg-type]
