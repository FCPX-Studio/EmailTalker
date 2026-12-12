"""
One handler per email kind: read what the email needs from the DB, render it, and return an EmailMessage
(the Resend params, plus its idempotency key). Sending is EmailSender's job, the same for every kind.

Events are thin (ids only, never a license key): the handlers read the rest from Postgres.
The repositories are sync: a DB call blocks the event loop while it runs, which is fine since EventConsumer
processes one message at a time.

Adding an email: a SendEmail subclass in the events package, a handler here, an entry in build_handlers,
and its kind in db EMAIL_KINDS (with a migration). Deploy EmailTalker before any producer publishes it.

Kinds: "license" (asked by AuthAPI), "trial_expired" (asked by EmailTalker's own TrialScanner).
"""
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from urllib.parse import quote, urlencode

from events import LicenseEmail, TrialExpiredEmail

from config import settings
from icons import ProductIcons
from repositories import LicenseLine, LicenseRepository, TrialRepository, trial_expired_key
from schemas.message import EmailMessage
from templates.render import render

EmailHandler = Callable[[Any], Awaitable[EmailMessage]]


class LicenseEmailHandler:
    """
    kind "license": the license keys of an order, published by AuthAPI once they are issued
    """

    kind = "license"

    def __init__(self, licenses: LicenseRepository, icons: ProductIcons) -> None:
        self.licenses = licenses
        self.icons = icons

    async def __call__(self, event: LicenseEmail) -> EmailMessage:
        # One license email per order: AuthAPI issues an order's licenses once
        key = f"license:order:{event.order_id}"
        data = self.licenses.license_email_data(event.order_id, event.user_license_ids)
        if not data.licenses:
            return EmailMessage.skip(key, self.kind, event.order_id, "no active license (revoked or not found)")

        count = len(data.licenses)
        icons = await self.icons.urls([line.bundle_id for line in data.licenses])
        html, text = render(
            "license",
            customer_name=_first_name(data.customer_name),
            paddle_order_id=data.paddle_order_id,
            license_count=count,
            products=_products(data.licenses, icons),
            support_email=settings.SUPPORT_EMAIL,
            website_url=settings.WEBSITE_URL,
            logo_url=settings.LOGO_URL,
        )
        params: Any = {
            "from": settings.EMAIL_FROM,
            "to": [data.recipient],
            "reply_to": settings.SUPPORT_EMAIL,
            "subject": "Your FCPX Studio license key" if count == 1 else "Your FCPX Studio license keys",
            "html": html,
            "text": text,
            "tags": [{"name": "kind", "value": self.kind}],
        }
        return EmailMessage(
            idempotency_key=key, kind=self.kind, order_id=event.order_id, params=params, recipient=data.recipient
        )


class TrialExpiredEmailHandler:
    """
    kind "trial_expired": a customer's trial of a product has ended, invite them to buy a license.
    Asked by EmailTalker's TrialScanner, once per customer and product
    """

    kind = "trial_expired"

    def __init__(self, trials: TrialRepository, icons: ProductIcons) -> None:
        self.trials = trials
        self.icons = icons

    async def __call__(self, event: TrialExpiredEmail) -> EmailMessage:
        key = trial_expired_key(event.user_id, event.product_id)
        data = self.trials.trial_email_data(event.user_id, event.product_id)
        # Checked again here: the customer may have bought between the scan and this event
        if data.purchased:
            return EmailMessage.skip(key, self.kind, event.order_id, "the customer bought a license of the product")
        if not data.for_sale:
            return EmailMessage.skip(key, self.kind, event.order_id, "the product is no longer sold")

        html, text = render(
            "trial_expired",
            customer_name=_first_name(data.customer_name),
            product_name=data.product_name,
            icon_url=await self.icons.url(data.bundle_id),
            buy_url=product_url(data.bundle_id, campaign=self.kind),
            support_email=settings.SUPPORT_EMAIL,
            website_url=settings.WEBSITE_URL,
            logo_url=settings.LOGO_URL,
        )
        params: Any = {
            "from": settings.EMAIL_FROM,
            "to": [data.recipient],
            "reply_to": settings.SUPPORT_EMAIL,
            "subject": f"Your {data.product_name} trial has ended",
            "html": html,
            "text": text,
            "tags": [{"name": "kind", "value": self.kind}],
        }
        return EmailMessage(
            idempotency_key=key, kind=self.kind, order_id=event.order_id, params=params, recipient=data.recipient
        )


def build_handlers(
    licenses: LicenseRepository | None = None,
    icons: ProductIcons | None = None,
    trials: TrialRepository | None = None,
) -> dict[str, EmailHandler]:
    """
    Email kind (SendEmail.kind) -> handler. A kind without a handler fails its event: retried, then
    dead-lettered, so it can be replayed once the handler is deployed.
    """
    icons = icons or ProductIcons()
    return {
        LicenseEmailHandler.kind: LicenseEmailHandler(licenses or LicenseRepository(), icons),
        TrialExpiredEmailHandler.kind: TrialExpiredEmailHandler(trials or TrialRepository(), icons),
    }


def download_url(path: str) -> str:
    """Same URL as PaddleSync's storage.download_url and the website's downloadHref()"""
    return f"{settings.DOWNLOAD_STORAGE_BASE_URL.rstrip('/')}/{quote(path, safe='/')}"


def product_url(bundle_id: str, campaign: str) -> str:
    """Page of a product on the website (settings.PRODUCT_URL), tagged with the email's campaign"""
    url = settings.PRODUCT_URL.replace("{bundle_id}", quote(bundle_id, safe=""))
    query = urlencode({"utm_source": "email", "utm_medium": "email", "utm_campaign": campaign})
    return f"{url}{'&' if '?' in url else '?'}{query}"


def _first_name(name: str | None) -> str | None:
    if not name or not name.strip():
        return None
    return name.split()[0]


def _format_date(value: datetime | None) -> str | None:
    if value is None:
        return None
    return f"{value:%B} {value.day}, {value.year}"


def _products(lines: list[LicenseLine], icons: dict[str, str | None]) -> list[dict[str, Any]]:
    """Group the licenses by product, in the order of `lines`. `icons`: bundle ID -> icon URL or None"""
    products: dict[str, dict[str, Any]] = {}
    for line in lines:
        product = products.setdefault(
            line.product_name,
            {
                "name": line.product_name,
                "version": line.version,
                "icon_url": icons.get(line.bundle_id),
                "download_url": download_url(line.download_path) if line.download_path else None,
                "licenses": [],
            },
        )
        product["licenses"].append(
            {
                "key": line.license_key,
                "name": line.license_name,
                "seats": line.activation_seats,
                "expires": _format_date(line.expires_at),
            }
        )
    return list(products.values())

