"""Page extraction tests. HTTP uses httpx.MockTransport; DNS is injected.

No test touches the network or performs real DNS lookups.
"""

import socket
from collections.abc import Callable

import httpx
import pytest

from app.services import extraction as extraction_module
from app.services.extraction import (
    MAX_DOWNLOAD_BYTES,
    MAX_REDIRECTS,
    MAX_TEXT_CHARS,
    NON_CONTENT_TAGS,
    USER_AGENT,
    BlockedURLError,
    EmptyPageError,
    ExtractedPage,
    ExtractionTimeoutError,
    InvalidURLError,
    PageExtractor,
    PageFetchError,
    PageHTTPError,
    UnsupportedContentTypeError,
)

REAL_CLIENT = httpx.Client
PUBLIC_IP = "93.184.216.34"
URL = "https://example.com/page"

Handler = Callable[[httpx.Request], httpx.Response]


def public_resolver(host: str) -> list[str]:
    return [PUBLIC_IP]


def forbidden_resolver(host: str) -> list[str]:
    raise AssertionError(f"resolver must not be called (host={host})")


def html_response(
    body: str | bytes,
    status: int = 200,
    content_type: str = "text/html; charset=utf-8",
) -> httpx.Response:
    content = body.encode("utf-8") if isinstance(body, str) else body
    return httpx.Response(status, headers={"content-type": content_type}, content=content)


def build(
    handler: Handler, resolver: Callable[[str], list[str]] = public_resolver
) -> tuple[PageExtractor, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = REAL_CLIENT(transport=httpx.MockTransport(recording))
    return PageExtractor(client=client, resolver=resolver), requests


def serving(body: str | bytes) -> Handler:
    return lambda request: html_response(body)


def raising(exc: Exception) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    return handler


# --- successful extraction -------------------------------------------------


def test_extracts_url_title_and_clean_text() -> None:
    html = """
    <html><head><title>Example Title</title><style>.x{color:red}</style></head>
    <body>
      <header>Site header</header><nav>Menu</nav>
      <main><h1>Heading</h1><p>Paragraph one.</p></main>
      <aside>Ad</aside><footer>Footer</footer><script>var a = 1;</script>
    </body></html>
    """
    extractor, _ = build(serving(html))

    page = extractor.extract(URL)

    assert page == ExtractedPage(url=URL, title="Example Title", text="Heading\nParagraph one.")


@pytest.mark.parametrize("tag", NON_CONTENT_TAGS)
def test_removes_non_content_elements(tag: str) -> None:
    html = f"<html><body><{tag}>REMOVE-ME</{tag}><p>Keep this</p></body></html>"
    extractor, _ = build(serving(html))

    page = extractor.extract(URL)

    assert page.text == "Keep this"


def test_removes_html_comments() -> None:
    extractor, _ = build(serving("<body><!-- hidden --><p>Visible</p></body>"))

    assert extractor.extract(URL).text == "Visible"


def test_normalizes_whitespace() -> None:
    html = "<p>Hello    world</p>\n\n\n<p>  Second\tline </p>"
    extractor, _ = build(serving(html))

    assert extractor.extract(URL).text == "Hello world\nSecond line"


def test_title_is_collapsed_and_excluded_from_text() -> None:
    extractor, _ = build(serving("<title>  My \n Page </title><p>Body</p>"))

    page = extractor.extract(URL)

    assert page.title == "My Page"
    assert page.text == "Body"


def test_missing_title_gives_empty_string() -> None:
    extractor, _ = build(serving("<p>No title here</p>"))

    assert extractor.extract(URL).title == ""


def test_text_is_limited_to_15000_characters() -> None:
    extractor, _ = build(serving(f"<p>{'a' * 20_000}</p>"))

    page = extractor.extract(URL)

    assert MAX_TEXT_CHARS == 15_000
    assert len(page.text) == 15_000


def test_decodes_declared_charset() -> None:
    body = "<title>Café</title><p>crème brûlée</p>".encode("iso-8859-1")
    handler = lambda request: html_response(body, content_type="text/html; charset=iso-8859-1")  # noqa: E731
    extractor, _ = build(handler)

    page = extractor.extract(URL)

    assert page.title == "Café"
    assert page.text == "crème brûlée"


def test_strips_surrounding_whitespace_from_url() -> None:
    extractor, requests = build(serving("<p>ok</p>"))

    extractor.extract(f"  {URL}  ")

    assert str(requests[0].url) == URL


def test_sends_user_agent_header() -> None:
    extractor, requests = build(serving("<p>ok</p>"))

    extractor.extract(URL)

    assert requests[0].headers["user-agent"] == USER_AGENT
    assert "ResearchIQ" in USER_AGENT


@pytest.mark.parametrize(
    "content_type", ["text/html", "text/plain", "application/xhtml+xml; charset=utf-8"]
)
def test_accepts_text_content_types(content_type: str) -> None:
    handler = lambda request: html_response("<p>ok</p>", content_type=content_type)  # noqa: E731
    extractor, _ = build(handler)

    assert extractor.extract(URL).text == "ok"


def test_accepts_missing_content_type() -> None:
    handler = lambda request: httpx.Response(200, content=b"<p>ok</p>")  # noqa: E731
    extractor, _ = build(handler)

    assert extractor.extract(URL).text == "ok"


# --- empty pages and content types ------------------------------------------


@pytest.mark.parametrize(
    "body",
    ["", "   \n\t ", "<html><body></body></html>", "<body><script>x()</script><nav>Menu</nav></body>"],
)
def test_empty_pages_raise(body: str) -> None:
    extractor, _ = build(serving(body))

    with pytest.raises(EmptyPageError):
        extractor.extract(URL)


@pytest.mark.parametrize("content_type", ["application/pdf", "image/png", "application/json"])
def test_unsupported_content_type_raises(content_type: str) -> None:
    handler = lambda request: html_response("data", content_type=content_type)  # noqa: E731
    extractor, _ = build(handler)

    with pytest.raises(UnsupportedContentTypeError):
        extractor.extract(URL)


def test_download_size_is_capped() -> None:
    consumed = 0
    chunk_size = 100_000

    def body():
        nonlocal consumed
        for _ in range(100):
            consumed += 1
            yield b"a" * chunk_size

    handler = lambda request: httpx.Response(  # noqa: E731
        200, headers={"content-type": "text/plain"}, content=body()
    )
    extractor, _ = build(handler)

    page = extractor.extract(URL)

    assert consumed <= MAX_DOWNLOAD_BYTES // chunk_size + 1
    assert len(page.text) == MAX_TEXT_CHARS


# --- invalid URLs -----------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "not a url",
        "example.com/page",
        "ftp://example.com/file",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "data:text/html,<p>x</p>",
        "http://",
        "https:///path",
        "https://user:secret@example.com/",
        "http://example.com:notaport/",
    ],
)
def test_invalid_urls_raise_without_any_request(url: str) -> None:
    extractor, requests = build(serving("<p>x</p>"), resolver=forbidden_resolver)

    with pytest.raises(InvalidURLError):
        extractor.extract(url)

    assert requests == []


# --- SSRF protection --------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://LOCALHOST:8000/admin",
        "http://localhost./",
        "http://app.localhost/",
        "http://printer.local/",
        "http://db.internal/",
        "http://127.0.0.1/",
        "http://127.1.2.3:8080/",
        "http://0.0.0.0/",
        "http://10.0.0.5/",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/",
        "http://224.0.0.1/",
        "http://[::1]/",
        "http://[fd00::1]/",
        "http://[fe80::1]/",
        "http://[::ffff:127.0.0.1]/",
    ],
)
def test_private_and_local_destinations_are_blocked(url: str) -> None:
    extractor, requests = build(serving("<p>secret</p>"), resolver=forbidden_resolver)

    with pytest.raises(BlockedURLError):
        extractor.extract(url)

    assert requests == []


@pytest.mark.parametrize("resolved", [["10.0.0.5"], ["127.0.0.1"], ["::1"], [PUBLIC_IP, "10.0.0.5"]])
def test_hostname_resolving_to_private_address_is_blocked(resolved: list[str]) -> None:
    extractor, requests = build(serving("<p>x</p>"), resolver=lambda host: resolved)

    with pytest.raises(BlockedURLError):
        extractor.extract("https://innocent-looking.example.org/")

    assert requests == []


def test_numeric_host_obfuscation_is_blocked_via_resolution() -> None:
    # Decimal form of 127.0.0.1: not a dotted IP literal, so it is resolved.
    extractor, requests = build(serving("<p>x</p>"), resolver=lambda host: ["127.0.0.1"])

    with pytest.raises(BlockedURLError):
        extractor.extract("http://2130706433/")

    assert requests == []


def test_public_ip_literal_is_allowed() -> None:
    extractor, requests = build(serving("<p>ok</p>"), resolver=forbidden_resolver)

    assert extractor.extract("http://93.184.216.34/").text == "ok"
    assert len(requests) == 1


def test_unresolvable_host_raises_fetch_error() -> None:
    def failing(host: str) -> list[str]:
        raise socket.gaierror("no such host")

    extractor, requests = build(serving("<p>x</p>"), resolver=failing)

    with pytest.raises(PageFetchError, match="resolve"):
        extractor.extract(URL)

    assert requests == []


def test_empty_resolution_raises_fetch_error() -> None:
    extractor, _ = build(serving("<p>x</p>"), resolver=lambda host: [])

    with pytest.raises(PageFetchError, match="resolve"):
        extractor.extract(URL)


# --- redirects --------------------------------------------------------------


def test_follows_relative_redirect_to_public_page() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new"})
        return html_response("<p>New page</p>")

    extractor, requests = build(handler)

    page = extractor.extract("https://example.com/old")

    assert page.url == "https://example.com/new"
    assert page.text == "New page"
    assert len(requests) == 2


@pytest.mark.parametrize(
    "location",
    ["http://169.254.169.254/latest/meta-data/", "http://127.0.0.1:8080/", "http://localhost/admin"],
)
def test_redirect_to_private_destination_is_blocked(location: str) -> None:
    handler = lambda request: httpx.Response(302, headers={"location": location})  # noqa: E731
    extractor, requests = build(handler)

    with pytest.raises(BlockedURLError):
        extractor.extract(URL)

    assert len(requests) == 1


def test_redirect_to_hostname_resolving_privately_is_blocked() -> None:
    handler = lambda request: httpx.Response(302, headers={"location": "https://evil.test/"})  # noqa: E731
    resolver = lambda host: ["10.1.2.3"] if host == "evil.test" else [PUBLIC_IP]  # noqa: E731
    extractor, requests = build(handler, resolver=resolver)

    with pytest.raises(BlockedURLError):
        extractor.extract(URL)

    assert len(requests) == 1


def test_redirect_to_non_http_scheme_is_rejected() -> None:
    handler = lambda request: httpx.Response(302, headers={"location": "file:///etc/passwd"})  # noqa: E731
    extractor, requests = build(handler)

    with pytest.raises(InvalidURLError):
        extractor.extract(URL)

    assert len(requests) == 1


def test_redirect_loop_raises_after_limit() -> None:
    handler = lambda request: httpx.Response(302, headers={"location": URL})  # noqa: E731
    extractor, requests = build(handler)

    with pytest.raises(PageFetchError, match="redirect"):
        extractor.extract(URL)

    assert len(requests) == MAX_REDIRECTS + 1


# --- HTTP, timeout and network errors ---------------------------------------


@pytest.mark.parametrize("status", [400, 403, 404, 429, 500, 503])
def test_http_error_status_raises(status: int) -> None:
    handler = lambda request: html_response("<p>error</p>", status=status)  # noqa: E731
    extractor, _ = build(handler)

    with pytest.raises(PageHTTPError) as info:
        extractor.extract(URL)

    assert info.value.status_code == status


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("slow"), httpx.ConnectTimeout("slow")])
def test_timeouts_raise_extraction_timeout_error(exc: Exception) -> None:
    extractor, _ = build(raising(exc))

    with pytest.raises(ExtractionTimeoutError):
        extractor.extract(URL)


def test_network_error_raises_fetch_error() -> None:
    extractor, _ = build(raising(httpx.ConnectError("refused")))

    with pytest.raises(PageFetchError, match="network"):
        extractor.extract(URL)


def test_unexpected_error_is_wrapped_and_chained() -> None:
    original = RuntimeError("boom")
    extractor, _ = build(raising(original))

    with pytest.raises(PageFetchError, match="unexpected") as info:
        extractor.extract(URL)

    assert info.value.__cause__ is original


# --- default client ---------------------------------------------------------


def test_default_client_uses_30_second_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_client(**kwargs: object) -> httpx.Client:
        seen.update(kwargs)
        return REAL_CLIENT(transport=httpx.MockTransport(lambda request: html_response("<p>ok</p>")))

    monkeypatch.setattr(extraction_module.httpx, "Client", fake_client)

    page = PageExtractor(resolver=public_resolver).extract(URL)

    timeout = seen["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert timeout.read == 30
    assert timeout.connect == 10
    assert page.text == "ok"
