"""
Application configuration

This module exposes a singleton `settings` instance that can be imported
throughout the project (e.g., from config import settings).
DB_*, REDIS_* and MQTT_* are read by the db, events and logger packages from the same environment.
"""
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class EmailTalkerSettings(BaseSettings):
    # Load .env
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,  # never print secrets in validation errors
    )

    APP_NAME: str = "EmailTalker"
    APP_DESCRIPTION: str = (
        "Sends the emails asked on the emails:send stream, and adds customers to the Resend segments of their "
        "products (emails:add_to_segment), through Resend."
    )

    # Resend API key (re_…). Required: the service doesn't start without it
    RESEND_API_KEY: SecretStr
    # Sender, on a domain verified in Resend, e.g. "FCPX Studio <licenses@fcpxstudio.shop>". Required
    EMAIL_FROM: str
    # Where customers' replies go, also shown in the emails as the support address
    SUPPORT_EMAIL: str = "contact@fcpxstudio.shop"
    # Seconds before a call to Resend is abandoned (the event is then retried)
    RESEND_TIMEOUT_SECONDS: int = 30
    # Calls to Resend per second, all kinds together (emails, contacts, segments). Resend rate limits the whole
    # team (10 per second on our account): above it, a call fails with 429 and its event is retried minutes later.
    # Kept at half, leaving room for other callers of the same account. 0: no limit
    RESEND_MAX_REQUESTS_PER_SECOND: float = 5

    # Website, linked in the emails' footer
    WEBSITE_URL: str = "https://fcpxstudio.shop"
    # Logo at the top of the emails: a public URL (mail clients block embedded images), served by the website
    # (Web/public/brand). 400 px wide, shown at 110 px: sharp on retina screens
    LOGO_URL: str = "https://fcpxstudio.shop/brand/fcpxstudio-logo-400.png"
    # Icon of each product in the emails, {bundle_id} replaced by Product.bundle_id. Served by the website
    # (Web/src/app/email/icons): 404 for a product without an icon, then the email shows none. Empty: no icons
    PRODUCT_ICON_URL: str = "https://fcpxstudio.shop/email/icons/{bundle_id}.png"
    # Page of a product on the website, {bundle_id} replaced by Product.bundle_id. Served by the website
    # (Web/src/app/go/[bundleId]): redirects to the product's page. Linked by the trial expired email
    PRODUCT_URL: str = "https://fcpxstudio.shop/go/{bundle_id}"

    # Trial expired emails (TrialScanner): finds the trials that ended and asks for their email on emails:send.
    # False: no scan (the emails already asked are still sent)
    TRIAL_EMAILS_ENABLED: bool = True
    # Hours between two scans. The first runs at startup: a restart rescans, which sends nothing twice
    TRIAL_SCAN_INTERVAL_HOURS: float = 24
    # Trials that ended more than this many days ago are never emailed: a scan missed for a while still finds
    # the recent ones, and the first deploy doesn't email every trial that ever ended
    TRIAL_EXPIRED_MAX_AGE_DAYS: int = 3


settings = EmailTalkerSettings()  # type: ignore
