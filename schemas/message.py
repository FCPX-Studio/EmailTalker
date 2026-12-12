from dataclasses import dataclass

import resend


@dataclass(frozen=True)
class EmailMessage:
    """
    What a handler builds from an event, and EmailSender delivers.

    `idempotency_key` names the logical email, e.g. "license:order:42": built from the event's ids, never from
    the content, so a redelivered event finds the same EmailSend row and Resend dedupes the same request.
    """

    idempotency_key: str
    # EmailSend.kind, the event's kind (db.models.email.EMAIL_KINDS)
    kind: str
    # EmailSend.order_id, None for an email that isn't about an order
    order_id: int | None
    # The Resend SDK's send params (from, to, subject, html, text...). None: nothing to send (skip_reason)
    params: resend.Emails.SendParams | None = None
    # EmailSend.recipient, the address in params["to"]
    recipient: str | None = None
    # Why there is nothing to send, stored in EmailSend.error with status skipped
    skip_reason: str | None = None

    @classmethod
    def skip(cls, idempotency_key: str, kind: str, order_id: int | None, reason: str) -> "EmailMessage":
        return cls(idempotency_key=idempotency_key, kind=kind, order_id=order_id, skip_reason=reason)
