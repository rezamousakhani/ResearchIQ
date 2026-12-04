"""Web page extraction service built on httpx and BeautifulSoup."""

import ipaddress
import socket
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup, Comment
from pydantic import BaseModel, ConfigDict

MAX_TEXT_CHARS = 15_000
MAX_DOWNLOAD_BYTES = 2_000_000
MAX_REDIRECTS = 5
DEFAULT_TIMEOUT_SECONDS = 30
CONNECT_TIMEOUT_SECONDS = 10
USER_AGENT = "ResearchIQ/0.1 (research assistant; portfolio project)"

NON_CONTENT_TAGS = ("script", "style", "nav", "footer", "header", "aside", "noscript")
ALLOWED_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml", "text/plain"})
ALLOWED_SCHEMES = frozenset({"http", "https"})
BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")
REQUEST_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9",
}

HostResolver = Callable[[str], list[str]]


class ExtractionError(Exception):
    """Base class for page extraction failures."""


class InvalidURLError(ExtractionError):
    """The URL is malformed or uses an unsupported scheme."""


class BlockedURLError(ExtractionError):
    """The URL targets localhost or a non-public network address."""


class ExtractionTimeoutError(ExtractionError):
    """The remote server did not respond in time."""


class PageFetchError(ExtractionError):
    """The page could not be fetched: network, DNS, redirect or unexpected error."""


class PageHTTPError(ExtractionError):
    """The server answered with an HTTP error status."""

    def __init__(self, status_code: int) -> None:
        super().__init__(f"The page returned HTTP {status_code}.")
        self.status_code = status_code


class UnsupportedContentTypeError(ExtractionError):
    """The response is not an HTML or plain-text document."""


class EmptyPageError(ExtractionError):
    """The page contains no extractable text."""


class ExtractedPage(BaseModel):
    """Clean content extracted from a web page."""

    model_config = ConfigDict(frozen=True)

    url: str
    title: str
    text: str


def _resolve_host(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return sorted({str(info[4][0]) for info in infos})


class PageExtractor:
    """Fetch a web page and return its title and clean text.

    The HTTP client and DNS resolver are injectable so tests can run
    without network access.
    """

    def __init__(
        self,
        client: httpx.Client | None = None,
        resolver: HostResolver | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._client = client
        self._resolver = resolver or _resolve_host
        self._timeout = timeout

    def extract(self, url: str) -> ExtractedPage:
        """Fetch `url` and return its title and text (max 15,000 characters)."""
        final_url, body, charset = self._fetch(url)
        return self._parse(final_url, body, charset)

    # --- fetching -----------------------------------------------------

    def _fetch(self, url: str) -> tuple[str, bytes, str | None]:
        current = self._validate_url(url)
        try:
            with self._open_client() as client:
                for _ in range(MAX_REDIRECTS + 1):
                    with client.stream(
                        "GET", current, headers=REQUEST_HEADERS, follow_redirects=False
                    ) as response:
                        if response.is_redirect:
                            current = self._redirect_target(current, response)
                            continue
                        self._check_response(response)
                        body = self._read_body(response)
                        return current, body, response.charset_encoding
                raise PageFetchError("Too many redirects.")
        except ExtractionError:
            raise
        except httpx.TimeoutException as exc:
            raise ExtractionTimeoutError("The request timed out.") from exc
        except httpx.InvalidURL as exc:
            raise InvalidURLError("The URL is invalid.") from exc
        except httpx.HTTPError as exc:
            raise PageFetchError("A network error occurred.") from exc
        except Exception as exc:
            raise PageFetchError("An unexpected error occurred while fetching.") from exc

    def _open_client(self) -> AbstractContextManager[httpx.Client]:
        if self._client is not None:
            return nullcontext(self._client)
        timeout = httpx.Timeout(self._timeout, connect=CONNECT_TIMEOUT_SECONDS)
        return httpx.Client(timeout=timeout)

    def _redirect_target(self, current: str, response: httpx.Response) -> str:
        location = response.headers["location"]
        return self._validate_url(urljoin(current, location))

    @staticmethod
    def _check_response(response: httpx.Response) -> None:
        if not response.is_success:
            raise PageHTTPError(response.status_code)
        content_type = response.headers.get("content-type", "")
        mime = content_type.split(";")[0].strip().lower()
        if mime and mime not in ALLOWED_CONTENT_TYPES:
            raise UnsupportedContentTypeError(f"Unsupported content type: {mime}.")

    @staticmethod
    def _read_body(response: httpx.Response) -> bytes:
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size >= MAX_DOWNLOAD_BYTES:
                break
        return b"".join(chunks)[:MAX_DOWNLOAD_BYTES]

    # --- URL safety ---------------------------------------------------

    def _validate_url(self, url: str) -> str:
        clean_url = (url or "").strip()
        if not clean_url:
            raise InvalidURLError("URL must not be empty.")
        try:
            parts = urlsplit(clean_url)
            host = parts.hostname
            _ = parts.port
        except ValueError as exc:
            raise InvalidURLError("The URL is malformed.") from exc
        if parts.scheme.lower() not in ALLOWED_SCHEMES:
            raise InvalidURLError("Only http and https URLs are supported.")
        if not host:
            raise InvalidURLError("The URL has no host.")
        if parts.username or parts.password:
            raise InvalidURLError("URLs with embedded credentials are not allowed.")
        self._ensure_public_host(host)
        return clean_url

    def _ensure_public_host(self, host: str) -> None:
        name = host.rstrip(".").lower()
        if not name:
            raise InvalidURLError("The URL has no host.")
        if name == "localhost" or name.endswith(BLOCKED_HOST_SUFFIXES):
            raise BlockedURLError("Local hostnames are not allowed.")
        for address in self._addresses_for(name):
            self._ensure_public_address(address)

    def _addresses_for(self, name: str) -> list[str]:
        try:
            ipaddress.ip_address(name)
        except ValueError:
            pass
        else:
            return [name]
        try:
            addresses = self._resolver(name)
        except OSError as exc:
            raise PageFetchError("Could not resolve the host name.") from exc
        if not addresses:
            raise PageFetchError("Could not resolve the host name.")
        return addresses

    @staticmethod
    def _ensure_public_address(address: str) -> None:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise BlockedURLError("The host resolved to an invalid address.") from exc
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise BlockedURLError("Private or local network addresses are not allowed.")

    # --- parsing ------------------------------------------------------

    @classmethod
    def _parse(cls, url: str, body: bytes, charset: str | None) -> ExtractedPage:
        soup = BeautifulSoup(body, "html.parser", from_encoding=charset)
        title = cls._extract_title(soup)
        text = cls._extract_text(soup)
        if not text:
            raise EmptyPageError("The page has no extractable text.")
        return ExtractedPage(url=url, title=title, text=text[:MAX_TEXT_CHARS].rstrip())

    @staticmethod
    def _extract_title(soup: BeautifulSoup) -> str:
        tag = soup.title
        return " ".join(tag.get_text().split()) if tag else ""

    @staticmethod
    def _extract_text(soup: BeautifulSoup) -> str:
        for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
            comment.extract()
        for tag in soup.find_all([*NON_CONTENT_TAGS, "title"]):
            tag.decompose()
        root = soup.body or soup
        lines = (" ".join(line.split()) for line in root.get_text("\n").splitlines())
        return "\n".join(line for line in lines if line)
