from dataclasses import dataclass, field

import pytest

from events import AddToSegment

from repositories import OrderContact
from schemas.exceptions import MissingDataError, ProviderUnavailableError
from segment_sync import SegmentSync, split_name


@dataclass
class FakeContacts:
    orders: dict[int, OrderContact] = field(default_factory=dict)

    def order_contact(self, order_id: int) -> OrderContact:
        if order_id not in self.orders:
            raise MissingDataError(f"Order {order_id} not found")
        return self.orders[order_id]


@dataclass
class FakeResend:
    """ResendAPI stand-in: contacts (email -> segment IDs) and segments (name -> ID) in memory"""

    contacts: dict[str, set[str]] = field(default_factory=dict)
    segments: dict[str, str] = field(default_factory=dict)
    created: list[tuple[str, str | None, str | None, list[str]]] = field(default_factory=list)
    added: list[tuple[str, str]] = field(default_factory=list)
    errors: list[Exception] = field(default_factory=list)

    async def segment_id(self, name: str) -> str:
        return self.segments.setdefault(name, f"seg_{name}")

    async def contact_segment_ids(self, email: str) -> set[str] | None:
        if self.errors:
            raise self.errors.pop(0)
        segments = self.contacts.get(email)
        return set(segments) if segments is not None else None

    async def create_contact(self, email: str, first_name, last_name, segment_ids: list[str]) -> None:
        self.created.append((email, first_name, last_name, segment_ids))
        self.contacts[email] = set(segment_ids)

    async def add_to_segment(self, email: str, segment_id: str) -> None:
        self.added.append((email, segment_id))
        self.contacts[email].add(segment_id)


ORDER = OrderContact(email="jane@b.test", name="Jane van Dyke", bundle_ids=["com.fcpx.a", "com.fcpx.b"])


def sync(resend: FakeResend, orders: dict[int, OrderContact] | None = None) -> SegmentSync:
    return SegmentSync(FakeContacts(orders if orders is not None else {1: ORDER}), resend)  # type: ignore[arg-type]


async def test_new_contact_is_created_in_every_segment() -> None:
    resend = FakeResend()
    await sync(resend)(AddToSegment(order_id=1))
    assert resend.created == [("jane@b.test", "Jane", "van Dyke", ["seg_com.fcpx.a", "seg_com.fcpx.b"])]
    assert resend.added == []


async def test_existing_contact_only_gets_missing_segments() -> None:
    resend = FakeResend(contacts={"jane@b.test": {"seg_com.fcpx.a", "seg_other"}})
    await sync(resend)(AddToSegment(order_id=1))
    assert resend.created == []
    assert resend.added == [("jane@b.test", "seg_com.fcpx.b")]


async def test_redelivery_changes_nothing() -> None:
    resend = FakeResend()
    handler = sync(resend)
    await handler(AddToSegment(order_id=1))
    await handler(AddToSegment(order_id=1))
    assert len(resend.created) == 1
    assert resend.added == []


async def test_order_without_product_calls_nothing() -> None:
    resend = FakeResend()
    await sync(resend, {1: OrderContact(email="jane@b.test", name=None, bundle_ids=[])})(AddToSegment(order_id=1))
    assert resend.created == [] and resend.contacts == {}


async def test_missing_order_is_retried() -> None:
    with pytest.raises(MissingDataError):
        await sync(FakeResend(), {})(AddToSegment(order_id=1))


async def test_provider_errors_are_raised() -> None:
    resend = FakeResend(errors=[ProviderUnavailableError("429 rate_limit_exceeded")])
    with pytest.raises(ProviderUnavailableError):
        await sync(resend)(AddToSegment(order_id=1))


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Jane van Dyke", ("Jane", "van Dyke")),
        ("  Jane  ", ("Jane", None)),
        ("", (None, None)),
        (None, (None, None)),
    ],
)
def test_split_name(name, expected) -> None:
    assert split_name(name) == expected
