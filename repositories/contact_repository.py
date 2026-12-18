from db import Database
from db.models import OrderItemRow, OrderRow, ProductLicenseRow, ProductRow

from dataclasses import dataclass

from sqlalchemy import Select, select
from sqlalchemy.orm import joinedload

from schemas.exceptions import MissingDataError


@dataclass(frozen=True)
class OrderContact:
    email: str
    # Full name, as given by Paddle
    name: str | None
    # Product.bundle_id of every plugin of the order, each once, sorted: the names of their Resend segments.
    # Empty for an order of assets only: its customer isn't added to Resend
    bundle_ids: list[str]


# Only these products get a Resend segment. The free Resend plan holds 3 segments and 1,000 contacts:
# plugins are the products with update emails, and an order of assets only adds no contact
SEGMENT_PRODUCT_TYPES = ("plugin",)


class ContactRepository(Database):
    """
    Reads who to add to which Resend segments (segment_sync.SegmentSync): the customer of an order, and its
    plugins (SEGMENT_PRODUCT_TYPES). Every line item counts, free, trial, paid or refunded.
    """

    def order_contact(self, order_id: int) -> OrderContact:
        """
        Raises:
            MissingDataError: The order doesn't exist (retried, then dead-lettered)
        """
        with self.session() as s:
            order = s.get(OrderRow, order_id, options=[joinedload(OrderRow.user)])
            if order is None:
                raise MissingDataError(f"Order {order_id} not found")

            bundle_ids = s.scalars(segment_bundle_ids_query(order_id)).all()
            return OrderContact(email=order.user.email, name=order.user.name, bundle_ids=list(bundle_ids))

    def order_ids(self) -> list[int]:
        """Every Order.id, oldest first (scripts/backfill_segments.py)"""
        with self.session() as s:
            return list(s.scalars(select(OrderRow.id).order_by(OrderRow.id)).all())


def segment_bundle_ids_query(order_id: int) -> Select[tuple[str]]:
    """Product.bundle_id of the plugins (SEGMENT_PRODUCT_TYPES) of an order, each once, sorted"""
    return (
        select(ProductRow.bundle_id)
        .select_from(OrderItemRow)
        .join(ProductLicenseRow, ProductLicenseRow.id == OrderItemRow.product_license_id)
        .join(ProductRow, ProductRow.id == ProductLicenseRow.product_id)
        .where(OrderItemRow.order_id == order_id, ProductRow.type.in_(SEGMENT_PRODUCT_TYPES))
        .distinct()
        .order_by(ProductRow.bundle_id)
    )
