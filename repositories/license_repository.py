from db import Database
from db.models import OrderRow, ProductLicenseRow, ProductRow, UserLicenseRow

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from schemas.exceptions import MissingDataError


@dataclass(frozen=True)
class LicenseLine:
    """One license key of the order, as the email shows it"""

    product_name: str
    # Product.bundle_id: finds the product's icon on the website (icons.ProductIcons)
    bundle_id: str
    # ProductVersion.label of the product's current version, None if it has none
    version: str | None
    # ProductVersion.download_path of that version, relative to DOWNLOAD_STORAGE_BASE_URL
    download_path: str | None
    # ProductLicense.name, e.g. "2 seats", "Lifetime"
    license_name: str
    # Secret: never log it
    license_key: str
    activation_seats: int
    # None = perpetual
    expires_at: datetime | None


@dataclass(frozen=True)
class LicenseEmailData:
    paddle_order_id: str
    recipient: str
    customer_name: str | None
    # Active licenses only (revoked ones are left out), ordered by product, then line item and unit
    licenses: list[LicenseLine]


class LicenseRepository(Database):
    """
    Reads what the license email needs: the order's customer, and its licenses with their product
    """

    def license_email_data(self, order_id: int, user_license_ids: list[int]) -> LicenseEmailData:
        """
        Args:
            order_id (int): Order.id
            user_license_ids (list[int]): UserLicense ids from the event. Only the customer's licenses that
                aren't revoked are kept

        Raises:
            MissingDataError: The order doesn't exist (retried, then dead-lettered)
        """
        with self.session() as s:
            order = s.get(OrderRow, order_id, options=[joinedload(OrderRow.user)])
            if order is None:
                raise MissingDataError(f"Order {order_id} not found")

            licenses = s.scalars(
                select(UserLicenseRow)
                .where(
                    UserLicenseRow.id.in_(user_license_ids),
                    UserLicenseRow.user_id == order.user_id,
                    UserLicenseRow.revoked_at.is_(None),
                )
                .options(
                    joinedload(UserLicenseRow.product_license)
                    .joinedload(ProductLicenseRow.product)
                    .joinedload(ProductRow.version)
                )
            ).all()

            lines = [_line(license) for license in licenses]
            lines.sort(key=lambda line: (line.product_name.lower(), line.license_name.lower(), line.license_key))
            return LicenseEmailData(
                paddle_order_id=order.paddle_order_id,
                recipient=order.user.email,
                customer_name=order.user.name,
                licenses=lines,
            )


def _line(license: UserLicenseRow) -> LicenseLine:
    product = license.product
    version = product.version
    return LicenseLine(
        product_name=product.name,
        bundle_id=product.bundle_id,
        version=version.label if version else None,
        download_path=version.download_path if version else None,
        license_name=license.product_license.name,
        license_key=license.license_key,
        activation_seats=license.activation_seats,
        expires_at=license.expires_at,
    )
