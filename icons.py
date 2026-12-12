"""
Product icons in the emails: a public URL per product on the website (/email/icons/<bundle_id>.png).
Not every product has one: the URL is checked with a HEAD request first, so an email never shows a broken image.
"""
import asyncio
import time
from urllib.parse import quote

import httpx

from config import settings
from logger import logger

# An email waits for this, keep it short: a missing icon is not an error
TIMEOUT_SECONDS = 3.0
# How long a check is trusted: an icon added on the website shows in emails within this time
CACHE_SECONDS = 3600


class ProductIcons:
    """Icon URL of a product, or None. Never raises: an email is sent without its icons rather than delayed"""

    def __init__(
        self, url_template: str | None = None, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        """
        Args:
            url_template (str | None): Defaults to settings.PRODUCT_ICON_URL. Empty: no icons
            transport (httpx.AsyncBaseTransport | None): For tests (httpx.MockTransport)
        """
        self.url_template = settings.PRODUCT_ICON_URL if url_template is None else url_template
        self.transport = transport
        # url -> (exists, checked at)
        self._checked: dict[str, tuple[bool, float]] = {}

    async def urls(self, bundle_ids: list[str]) -> dict[str, str | None]:
        """Icon URL of each bundle ID (None if it has none), checked concurrently"""
        unique = list(dict.fromkeys(bundle_ids))
        found = await asyncio.gather(*(self.url(bundle_id) for bundle_id in unique))
        return dict(zip(unique, found))

    async def url(self, bundle_id: str) -> str | None:
        if not self.url_template:
            return None
        url = self.url_template.replace("{bundle_id}", quote(bundle_id, safe=""))
        cached = self._checked.get(url)
        if cached is not None and time.monotonic() - cached[1] < CACHE_SECONDS:
            return url if cached[0] else None

        exists = await self._exists(url)
        if exists is not None:  # a failed check isn't cached: the next email tries again
            self._checked[url] = (exists, time.monotonic())
        return url if exists else None

    async def _exists(self, url: str) -> bool | None:
        """True if the URL serves an image, False if not (404...), None if the check failed"""
        try:
            async with httpx.AsyncClient(
                timeout=TIMEOUT_SECONDS, follow_redirects=True, transport=self.transport
            ) as client:
                response = await client.head(url)
        except httpx.HTTPError as e:
            logger.warning("Icon check failed for %s: %s", url, str(e) or type(e).__name__)
            return None
        if response.status_code >= 500:
            logger.warning("Icon check failed for %s: HTTP %d", url, response.status_code)
            return None
        return response.is_success and response.headers.get("content-type", "").startswith("image/")
