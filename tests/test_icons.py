import httpx

from icons import ProductIcons

TEMPLATE = "https://site.test/email/icons/{bundle_id}.png"


def transport(responses: dict[str, httpx.Response | Exception], seen: list[str]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "HEAD"
        seen.append(str(request.url))
        result = responses.get(str(request.url), httpx.Response(404, headers={"content-type": "text/plain"}))
        if isinstance(result, Exception):
            raise result
        return result

    return httpx.MockTransport(handle)


PNG = httpx.Response(200, headers={"content-type": "image/png"})


async def test_urls_only_for_existing_icons() -> None:
    seen: list[str] = []
    icons = ProductIcons(TEMPLATE, transport({"https://site.test/email/icons/com.x.A.png": PNG}, seen))
    assert await icons.urls(["com.x.A", "com.x.B", "com.x.A"]) == {
        "com.x.A": "https://site.test/email/icons/com.x.A.png",
        "com.x.B": None,
    }
    assert len(seen) == 2  # duplicates checked once


async def test_checks_are_cached() -> None:
    seen: list[str] = []
    icons = ProductIcons(TEMPLATE, transport({"https://site.test/email/icons/com.x.A.png": PNG}, seen))
    await icons.url("com.x.A")
    await icons.url("com.x.A")
    await icons.url("com.x.B")
    await icons.url("com.x.B")
    assert len(seen) == 2


async def test_failed_check_means_no_icon_and_is_retried() -> None:
    seen: list[str] = []
    url = "https://site.test/email/icons/com.x.A.png"
    icons = ProductIcons(TEMPLATE, transport({url: httpx.ConnectTimeout("slow")}, seen))
    assert await icons.url("com.x.A") is None
    assert await icons.url("com.x.A") is None
    assert len(seen) == 2


async def test_non_image_is_no_icon() -> None:
    url = "https://site.test/email/icons/com.x.A.png"
    icons = ProductIcons(TEMPLATE, transport({url: httpx.Response(200, headers={"content-type": "text/html"})}, []))
    assert await icons.url("com.x.A") is None


async def test_empty_template_disables_icons() -> None:
    seen: list[str] = []
    assert await ProductIcons("", transport({}, seen)).url("com.x.A") is None
    assert seen == []
