from db import Database
from db.models import EmailSendRow

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

PENDING = "pending"


class EmailRepository(Database):
    """
    Writes EmailSend (owned by EmailTalker): one row per logical email, found by its idempotency key.
    Only a pending row changes: sent, failed and skipped are final.
    """

    def claim(self, idempotency_key: str, kind: str, order_id: int | None) -> str:
        """
        Create the email's row (pending) if it doesn't exist yet.

        Returns:
            str: The row's status. Anything but "pending" means the email is already handled
        """
        with self.session() as s:
            s.execute(
                insert(EmailSendRow)
                .values(idempotency_key=idempotency_key, kind=kind, order_id=order_id)
                .on_conflict_do_nothing(index_elements=[EmailSendRow.idempotency_key])
            )
            status = s.scalar(select(EmailSendRow.status).where(EmailSendRow.idempotency_key == idempotency_key))
            assert status is not None  # inserted or already there
            return status

    def start_attempt(self, idempotency_key: str, recipient: str | None) -> int | None:
        """
        Count a call to the provider, committed before the call.

        Returns:
            int | None: Calls made for this email, this one included. None if the row is no longer pending
        """
        with self.session() as s:
            return s.scalar(
                update(EmailSendRow)
                .where(EmailSendRow.idempotency_key == idempotency_key, EmailSendRow.status == PENDING)
                .values(attempts=EmailSendRow.attempts + 1, recipient=recipient)
                .returning(EmailSendRow.attempts)
            )

    def mark_sent(self, idempotency_key: str, provider_message_id: str | None, note: str | None = None) -> None:
        """
        Args:
            provider_message_id (str | None): Resend's email ID. None when Resend accepted it earlier and the ID was lost
            note (str | None): Stored in `error`, e.g. why the ID is missing
        """
        self._finish(
            idempotency_key, status="sent", provider_message_id=provider_message_id, error=note, sent_at=func.now()
        )

    def mark_failed(self, idempotency_key: str, error: str) -> None:
        self._finish(idempotency_key, status="failed", error=error)

    def mark_skipped(self, idempotency_key: str, reason: str) -> None:
        self._finish(idempotency_key, status="skipped", error=reason)

    def record_error(self, idempotency_key: str, error: str) -> None:
        """Keep the last transient error on a row that stays pending (the event is retried)"""
        with self.session() as s:
            s.execute(
                update(EmailSendRow)
                .where(EmailSendRow.idempotency_key == idempotency_key, EmailSendRow.status == PENDING)
                .values(error=error[:500])
            )

    def _finish(self, idempotency_key: str, **values: object) -> None:
        if isinstance(values.get("error"), str):
            values["error"] = values["error"][:500]  # type: ignore[index]
        with self.session() as s:
            s.execute(
                update(EmailSendRow)
                .where(EmailSendRow.idempotency_key == idempotency_key, EmailSendRow.status == PENDING)
                .values(**values)
            )
