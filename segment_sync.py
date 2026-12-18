"""
emails:add_to_segment: adds the customer of an order to the Resend segment of each plugin of the order, for
the product update broadcasts sent from the Resend dashboard. Every order counts: free, trial or paid. Assets
get no segment (ContactRepository.SEGMENT_PRODUCT_TYPES): an order of assets only adds no contact.

A segment is named after Product.bundle_id, found or created by ResendAPI.segment_id. The contact is created
the first time, with its name. A contact that already exists only gets the segments it lacks: its name and its
subscription are never touched, so a customer who unsubscribed stays unsubscribed.

Idempotent: a redelivered event finds the contact already in its segments and calls nothing more.
"""
from events import AddToSegment
from logger import logger

from repositories import ContactRepository
from resend_api import ResendAPI


class SegmentSync:
    def __init__(self, contacts: ContactRepository, provider: ResendAPI) -> None:
        self.contacts = contacts
        self.provider = provider

    async def __call__(self, event: AddToSegment) -> None:
        """
        Raises:
            MissingDataError: The order isn't in the DB (retried)
            ProviderUnavailableError, ProviderConfigError...: see resend_api.classify (retried, then dead-lettered)
        """
        # Sync DB call: blocks the loop for one short query, like the email handlers
        contact = self.contacts.order_contact(event.order_id)
        if not contact.bundle_ids:
            logger.info("Order %s: no plugin, no segment", event.order_id)
            return

        segment_ids = [await self.provider.segment_id(bundle_id) for bundle_id in contact.bundle_ids]
        current = await self.provider.contact_segment_ids(contact.email)

        if current is None:
            first_name, last_name = split_name(contact.name)
            await self.provider.create_contact(contact.email, first_name, last_name, segment_ids)
            added = len(segment_ids)
        else:
            missing = [segment_id for segment_id in segment_ids if segment_id not in current]
            for segment_id in missing:
                await self.provider.add_to_segment(contact.email, segment_id)
            added = len(missing)

        # Never the email: counts and bundle IDs only
        logger.info(
            "Order %s: %s contact, added to %d of %d segment(s) (%s)",
            event.order_id,
            "new" if current is None else "existing",
            added,
            len(segment_ids),
            ", ".join(contact.bundle_ids),
        )


def split_name(name: str | None) -> tuple[str | None, str | None]:
    """'Jane van Dyke' -> ('Jane', 'van Dyke'). None or blank -> (None, None)"""
    parts = (name or "").split()
    if not parts:
        return None, None
    return parts[0], " ".join(parts[1:]) or None
