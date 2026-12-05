"""Pure helpers for the ResearchIQ report view.

No Streamlit imports here, so everything is unit-testable. Every function that
returns HTML escapes all dynamic values: report text, titles, domains and URLs
come from the web and the LLM and must never be trusted as markup.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

Source = Mapping[str, Any]

_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_H2 = re.compile(r"^##[ \t]+(.+?)[ \t]*#*[ \t]*$")
_INLINE_CODE = re.compile(r"(`+[^`\n]*`+)")
_CITATION = re.compile(r"\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\](?![(:])")
_MOBILE_UA = re.compile(r"iPhone|iPod|Android.+Mobile|Windows Phone|Mobile", re.IGNORECASE)

ERROR_HINTS: dict[int | None, str] = {
    None: "Please try again in a moment.",
    422: "Try rewording your topic or making it broader.",
    429: "Please wait a little before trying again.",
    500: "Something went wrong on our side. Please try again shortly.",
    502: "A search or AI provider is temporarily unavailable. Try again shortly.",
    503: "The service is temporarily unavailable. Please try again later.",
    504: "The request took too long. A narrower topic can help.",
}


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


# --- report structure -----------------------------------------------------


@dataclass(frozen=True)
class Section:
    title: str
    body: str


@dataclass(frozen=True)
class ReportParts:
    preamble: str
    sections: tuple[Section, ...]


def plain_title(title: str) -> str:
    """Strip emphasis/code markers so headings compare and render cleanly."""
    return " ".join(re.sub(r"[*_`]", "", title).split())


def split_report(markdown: str) -> ReportParts:
    """Split at level-2 headings (`## `), ignoring headings inside code fences."""
    preamble: list[str] = []
    sections: list[Section] = []
    title: str | None = None
    buffer: list[str] = []
    fence: str | None = None
    for line in markdown.splitlines():
        fence_match = _FENCE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if fence is None:
                fence = marker
            elif marker == fence:
                fence = None
        heading = None if (fence is not None or fence_match) else _H2.match(line)
        if heading:
            if title is not None:
                sections.append(Section(title, "\n".join(buffer).strip()))
            title = plain_title(heading.group(1))
            buffer = []
        elif title is None:
            preamble.append(line)
        else:
            buffer.append(line)
    if title is not None:
        sections.append(Section(title, "\n".join(buffer).strip()))
    return ReportParts("\n".join(preamble).strip(), tuple(sections))


def is_summary(title: str) -> bool:
    return "executive summary" in title.lower()


def is_references(title: str) -> bool:
    return title.lower().startswith("sources")


# --- citations ------------------------------------------------------------


def cited_numbers(sources: Iterable[Source]) -> frozenset[int]:
    """Citation numbers that actually exist (extracted sources only)."""
    numbers = set()
    for source in sources:
        number = source.get("number")
        if isinstance(number, int) and not isinstance(number, bool) and number > 0:
            numbers.add(number)
    return frozenset(numbers)


def _map_prose(markdown: str, transform: Callable[[str], str]) -> str:
    """Apply `transform` to text outside code fences and inline code."""
    out: list[str] = []
    fence: str | None = None
    for line in markdown.split("\n"):
        fence_match = _FENCE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if fence is None:
                fence = marker
            elif marker == fence:
                fence = None
            out.append(line)
        elif fence is not None:
            out.append(line)
        else:
            pieces = _INLINE_CODE.split(line)
            out.append("".join(p if i % 2 else transform(p) for i, p in enumerate(pieces)))
    return "\n".join(out)


def link_citations(markdown: str, valid_numbers: Iterable[int]) -> str:
    """Turn `[n]` / `[n, m]` markers into `[n](#source-n)` links.

    Only numbers that exist are linked; anything else is left untouched, as are
    existing links, reference definitions, code spans and fenced code.
    """
    valid = frozenset(valid_numbers)

    def replace(match: re.Match[str]) -> str:
        numbers = [int(n) for n in re.split(r"\s*,\s*", match.group(1))]
        if not all(n in valid for n in numbers):
            return match.group(0)
        return "".join(f"[{n}](#source-{n})" for n in numbers)

    return _map_prose(markdown, lambda text: _CITATION.sub(replace, text))


# --- URLs and names -------------------------------------------------------


def safe_http_url(url: object) -> str | None:
    """The URL if it is a plain http(s) URL with a host, otherwise None."""
    if not isinstance(url, str):
        return None
    clean = url.strip()
    if not clean or any(ch <= " " or ch == "\x7f" for ch in clean):
        return None
    try:
        parts = urlsplit(clean)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https"} or not host:
        return None
    return clean


def domain_of(url: object) -> str:
    clean = safe_http_url(url)
    if clean is None:
        return ""
    return (urlsplit(clean).hostname or "").lower().removeprefix("www.")


def slugify(text: str, max_length: int = 48) -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")[:max_length].strip("-")
    return slug or "report"


def report_filename(query: str) -> str:
    return f"researchiq-{slugify(query)}.md"


def build_markdown_export(query: str, markdown: str) -> str:
    title = " ".join(query.split()) or "Research report"
    return f"# {title}\n\n{markdown.strip()}\n"


def looks_mobile(user_agent: str | None) -> bool:
    """Phones only; tablets keep the desktop layout."""
    return bool(user_agent and _MOBILE_UA.search(user_agent))


def error_hint(status_code: int | None) -> str:
    return ERROR_HINTS.get(status_code, ERROR_HINTS[500])


def coverage_label(extracted: int, failed: int) -> str:
    total = extracted + failed
    if total == 0:
        return "No sources"
    return f"{extracted} of {total} {'source' if total == 1 else 'sources'} read"


# --- HTML fragments (all dynamic values escaped; single-line on purpose) ----


def section_heading_html(index: int, title: str) -> str:
    return f'<h2 class="riq-h2"><span>{index:02d}</span>{esc(title)}</h2>'


def notice_html(message: str, hint: str = "", kind: str = "error") -> str:
    kind = kind if kind in {"error", "warn", "info"} else "error"
    hint_html = f'<div class="riq-notice-hint">{esc(hint)}</div>' if hint else ""
    return (
        f'<div class="riq-notice riq-notice-{kind}" role="alert">'
        f'<div><div class="riq-notice-msg">{esc(message)}</div>{hint_html}</div></div>'
    )


def _read_sources(sources: Iterable[Source]) -> list[Source]:
    read = [
        s for s in sources
        if s.get("status") == "extracted" and isinstance(s.get("number"), int)
    ]
    return sorted(read, key=lambda s: s["number"])


def source_card_html(source: Source) -> str:
    number = int(source["number"])
    url = safe_http_url(source.get("url"))
    domain = domain_of(url)
    title = " ".join(str(source.get("title") or "").split()) or domain or "Untitled source"
    open_link = (
        f'<a class="riq-open" href="{esc(url)}" target="_blank" rel="noopener noreferrer" '
        f'aria-label="Open source {number} in a new tab">Open ↗</a>'
        if url
        else ""
    )
    meta = (f"<span>{esc(domain)}</span>" if domain else "") + '<span class="riq-ok">● read</span>'
    return (
        f'<div class="riq-src" id="source-{number}"><span class="riq-badge">{number}</span>'
        f'<div class="riq-src-main"><div class="riq-src-title">{esc(title)}</div>'
        f'<div class="riq-src-meta">{meta}</div></div>{open_link}</div>'
    )


def source_cards_html(sources: Iterable[Source]) -> str:
    return "".join(source_card_html(s) for s in _read_sources(sources))


def failed_sources_html(sources: Iterable[Source]) -> str:
    failed = [s for s in sources if s.get("status") == "failed"]
    if not failed:
        return ""
    rows = []
    for source in failed:
        label = domain_of(source.get("url")) or " ".join(str(source.get("title") or "").split())
        rows.append(
            '<div class="riq-fail"><span class="riq-dot" aria-hidden="true"></span>'
            f'<span class="riq-fail-name">{esc(label or "Unknown source")}</span>'
            '<span class="riq-fail-tag">Unavailable</span></div>'
        )
    return f'<div class="riq-group">Could not be read · {len(failed)}</div>' + "".join(rows)


def run_details_html(extracted: int, failed: int, language: str, usage_text: str) -> str:
    rows = (
        ("Sources read", str(extracted)),
        ("Sources unavailable", str(failed)),
        ("Report language", language),
        ("Token usage", usage_text),
    )
    items = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in rows)
    return f'<dl class="riq-run">{items}</dl>'
