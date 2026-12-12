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
    APP_DESCRIPTION: str = "Sends the emails asked on the emails:send stream, through Resend."

    # Resend API key (re_…). Required: the service doesn't start without it
    RESEND_API_KEY: SecretStr
    # Sender, on a domain verified in Resend, e.g. "FCPX Studio <licenses@fcpxstudio.shop>". Required
    EMAIL_FROM: str
    # Where customers' replies go, also shown in the emails as the support address
    SUPPORT_EMAIL: str = "contact@fcpxstudio.shop"
    # Seconds before a call to Resend is abandoned (the event is then retried)
    RESEND_TIMEOUT_SECONDS: int = 30

    # Public base URL of the download storage (Cloudflare R2 bucket), as in PaddleSync. Required:
    # the license email links each product's installer (ProductVersion.download_path is relative to it)
    DOWNLOAD_STORAGE_BASE_URL: str
    # Website, linked in the emails' footer
    WEBSITE_URL: str = "https://fcpxstudio.shop"


settings = EmailTalkerSettings()  # type: ignore
