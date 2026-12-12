"""
How a failed send is handled (see sender.EmailSender.deliver and listener.hot_event):

- PermanentError: Resend refused the recipient for good (invalid address). EmailSend -> failed, event acked.
- AlreadySentError: Resend already accepted an email under this idempotency key. EmailSend -> sent, event acked.
- ProviderUnavailableError (events.RetryLater): rate limit, Resend down, network. Retried later, one WARNING line.
- ProviderConfigError: bad API key, unverified domain, invalid sender... Retried with a traceback, then
  dead-lettered (`emails:send:dead`): fix the configuration, then replay the entry.
- MissingDataError (events.RetryLater): a row the email needs isn't in the DB.
"""
from events import RetryLater


class PermanentError(Exception):
    """The email can never be sent: retrying won't help"""


class AlreadySentError(Exception):
    """Resend already accepted an email under this idempotency key (the reply to it was lost)"""


class ProviderUnavailableError(RetryLater):
    """Resend can't take the email now (rate limit, quota, 5xx, network): retried later"""


class ProviderConfigError(Exception):
    """Resend refused the request because of our configuration (API key, sender domain...)"""


class MissingDataError(RetryLater):
    """A row the email needs (Order, User) is missing"""
