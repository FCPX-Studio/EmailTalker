from db import Database
from db.models import (
    EmailSendRow,
    OrderItemRow,
    OrderRow,
    ProductLicenseRow,
    ProductRow,
    UserLicenseRow,
    UserRow,
)

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import String, and_, cast, exists, literal, select
from sqlalchemy.orm import aliased

from schemas.exceptions import MissingDataError

TRIAL_EXPIRED_KIND = "trial_expired"


def trial_expired_key(user_id: int, product_id: int) -> str:
    """EmailSend.idempotency_key of the trial expired email: one per customer and product"""
    return f"{TRIAL_EXPIRED_KIND}:user:{user_id}:product:{product_id}"


@dataclass(frozen=True)
class ExpiredTrial:
    # The trial order (Order.id): the latest one if the customer took the trial of the product more than once
    order_id: int
    user_id: int
    product_id: int


@dataclass(frozen=True)
class TrialEmailData:
    recipient: str
    customer_name: str | None
    product_name: str
    # Product.bundle_id: finds the product's icon and page on the website
    bundle_id: str
    # The customer already holds an active (not revoked) license of the product
    purchased: bool
    # The product is still sold: not archived, with a paid license that isn't archived
    for_sale: bool


class TrialRepository(Database):
    """
    Finds the trials that just ended, and reads what their email needs.

    A trial (UserTrial) is anonymous, bound to a machine: the customer is the one of the free Paddle order of a
    trial price (OrderItem whose ProductLicense.is_trial). The trial is taken to end at
    Order.created_at + ProductLicense.life_duration: the installer usually starts it the day of the order.
    """

    def expired_trials(self, now: datetime, max_age: timedelta) -> list[ExpiredTrial]:
        """
        Trials that ended in (now - max_age, now], one per customer and product, leaving out:
        - refunded trial line items, archived products;
        - customers who hold an active license of the product (they bought it);
        - customers who already have the email (an EmailSend row with its key, whatever its status).

        max_age bounds how far back the scan looks: a scan missed for a while still finds them, and the
        first deploy doesn't email every trial that ever ended.
        """
        expires_at = OrderRow.created_at + ProductLicenseRow.life_duration
        key = (
            literal(f"{TRIAL_EXPIRED_KIND}:user:")
            + cast(OrderRow.user_id, String)
            + literal(":product:")
            + cast(ProductLicenseRow.product_id, String)
        )
        owned = aliased(ProductLicenseRow)
        purchased = exists().where(
            UserLicenseRow.product_license_id == owned.id,
            owned.product_id == ProductLicenseRow.product_id,
            UserLicenseRow.user_id == OrderRow.user_id,
            UserLicenseRow.revoked_at.is_(None),
        )
        already_emailed = exists().where(EmailSendRow.idempotency_key == key)

        query = (
            select(OrderRow.id, OrderRow.user_id, ProductLicenseRow.product_id)
            .select_from(OrderItemRow)
            .join(OrderRow, OrderRow.id == OrderItemRow.order_id)
            .join(ProductLicenseRow, ProductLicenseRow.id == OrderItemRow.product_license_id)
            .join(ProductRow, ProductRow.id == ProductLicenseRow.product_id)
            .where(
                ProductLicenseRow.is_trial.is_(True),
                ProductLicenseRow.life_duration.is_not(None),
                OrderItemRow.refunded_at.is_(None),
                ProductRow.archived.is_(False),
                expires_at <= now,
                expires_at > now - max_age,
                ~purchased,
                ~already_emailed,
            )
            .distinct(OrderRow.user_id, ProductLicenseRow.product_id)
            .order_by(OrderRow.user_id, ProductLicenseRow.product_id, OrderRow.created_at.desc())
        )
        with self.session() as s:
            return [ExpiredTrial(order_id, user_id, product_id) for order_id, user_id, product_id in s.execute(query)]

    def trial_email_data(self, user_id: int, product_id: int) -> TrialEmailData:
        """
        Raises:
            MissingDataError: The user or the product doesn't exist (retried, then dead-lettered)
        """
        with self.session() as s:
            user = s.get(UserRow, user_id)
            if user is None:
                raise MissingDataError(f"User {user_id} not found")
            product = s.get(ProductRow, product_id)
            if product is None:
                raise MissingDataError(f"Product {product_id} not found")

            owned = aliased(ProductLicenseRow)
            purchased = s.scalar(
                select(
                    exists().where(
                        UserLicenseRow.product_license_id == owned.id,
                        owned.product_id == product_id,
                        UserLicenseRow.user_id == user_id,
                        UserLicenseRow.revoked_at.is_(None),
                    )
                )
            )
            sold = s.scalar(
                select(
                    exists().where(
                        and_(
                            ProductLicenseRow.product_id == product_id,
                            ProductLicenseRow.is_trial.is_(False),
                            ProductLicenseRow.archived.is_(False),
                            ProductLicenseRow.price > 0,
                        )
                    )
                )
            )
            return TrialEmailData(
                recipient=user.email,
                customer_name=user.name,
                product_name=product.name,
                bundle_id=product.bundle_id,
                purchased=bool(purchased),
                for_sale=bool(sold) and not product.archived,
            )
