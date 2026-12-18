from db import Database
from db.models import OrderItemRow, OrderRow, ProductLicenseRow, ProductRow

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from schemas.exceptions import MissingDataError


@dataclass(frozen=True)
class OrderContact:
    email: str
    # Full name, as given by Paddle
    name: str | None
    # Product.bundle_id of every product of the order, each once, sorted: the names of their Resend segments
    bundle_ids: list[str]


class ContactRepository(Database):
    """
    Reads who to add to which Resend segments (segment_sync.SegmentSync): the customer of an order, and its
    products. Every line item counts, free, trial, paid or refunded.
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

            bundle_ids = s.scalars(
                select(ProductRow.bundle_id)
                .select_from(OrderItemRow)
                .join(ProductLicenseRow, ProductLicenseRow.id == OrderItemRow.product_license_id)
                .join(ProductRow, ProductRow.id == ProductLicenseRow.product_id)
                .where(OrderItemRow.order_id == order_id)
                .distinct()
                .order_by(ProductRow.bundle_id)
            ).all()
            return OrderContact(email=order.user.email, name=order.user.name, bundle_ids=list(bundle_ids))

    def order_ids(self) -> list[int]:
        """Every Order.id, oldest first (scripts/backfill_segments.py)"""
        with self.session() as s:
            return list(s.scalars(select(OrderRow.id).order_by(OrderRow.id)).all())
