"""Frontend helper tests: pure functions only, no Streamlit and no network."""

import json
import math
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from frontend import globe, report_view, theme

SOURCES = [
    {"number": 1, "title": "One", "url": "https://www.example.com/a", "status": "extracted"},
    {"number": None, "title": "Bad", "url": "https://failed.example.org/x", "status": "failed"},
    {"number": 2, "title": "Two", "url": "https://example.net/b", "status": "extracted"},
]

# --- report splitting -------------------------------------------------------


def test_split_report_sections_and_preamble() -> None:
    md = "Intro line\n\n## Executive Summary\nSummary [1].\n\n## Key Findings\n- a\n- b\n"

    parts = report_view.split_report(md)

    assert parts.preamble == "Intro line"
    assert [s.title for s in parts.sections] == ["Executive Summary", "Key Findings"]
    assert parts.sections[0].body == "Summary [1]."
    assert parts.sections[1].body == "- a\n- b"


def test_split_report_ignores_h3_and_code_fences() -> None:
    md = "## A\n### Sub\ntext\n```\n## not a heading\n```\n## B\nend"

    parts = report_view.split_report(md)

    assert [s.title for s in parts.sections] == ["A", "B"]
    assert "## not a heading" in parts.sections[0].body
    assert "### Sub" in parts.sections[0].body


def test_split_report_without_headings_has_only_preamble() -> None:
    parts = report_view.split_report("just text")

    assert parts.sections == ()
    assert parts.preamble == "just text"


def test_titles_are_cleaned_and_classified() -> None:
    parts = report_view.split_report("## **Executive Summary**\nx\n## Sources & References\ny")

    assert report_view.is_summary(parts.sections[0].title)
    assert report_view.is_references(parts.sections[1].title)
    assert not report_view.is_references(parts.sections[0].title)


# --- citations --------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Claim [1].", "Claim [1](#source-1)."),
        ("Claim [1][2].", "Claim [1](#source-1)[2](#source-2)."),
        ("Claim [1, 2].", "Claim [1](#source-1)[2](#source-2)."),
        ("Claim [1,2].", "Claim [1](#source-1)[2](#source-2)."),
        ("Unknown [7].", "Unknown [7]."),
        ("Partly unknown [1, 7].", "Partly unknown [1, 7]."),
        ("Year [2024].", "Year [2024]."),
        ("Link [1](https://x.test).", "Link [1](https://x.test)."),
        ("Def\n[1]: https://x.test", "Def\n[1]: https://x.test"),
        ("Code `[1]` stays.", "Code `[1]` stays."),
        ("```\n[1]\n```\nOutside [2].", "```\n[1]\n```\nOutside [2](#source-2)."),
    ],
)
def test_link_citations(text: str, expected: str) -> None:
    assert report_view.link_citations(text, {1, 2}) == expected


def test_cited_numbers_only_counts_real_numbers() -> None:
    assert report_view.cited_numbers(SOURCES) == frozenset({1, 2})
    assert report_view.cited_numbers([{"number": True}, {"number": 0}, {}]) == frozenset()


# --- urls, names, export ----------------------------------------------------


@pytest.mark.parametrize(
    "url",
    ["javascript:alert(1)", "data:text/html,x", "ftp://a.com/", "https://", "", None,
     "https://a.com/ x", "https://a.com/\nx", 5],
)
def test_unsafe_urls_are_rejected(url: object) -> None:
    assert report_view.safe_http_url(url) is None


def test_safe_url_and_domain() -> None:
    assert report_view.safe_http_url(" https://Example.com/a?b=1 ") == "https://Example.com/a?b=1"
    assert report_view.domain_of("https://www.Example.com/a") == "example.com"
    assert report_view.domain_of("javascript:alert(1)") == ""


@pytest.mark.parametrize(
    ("query", "slug"),
    [
        ("Solid-state batteries", "solid-state-batteries"),
        ("  CRISPR: gene therapy!! ", "crispr-gene-therapy"),
        ("انرژی", "report"),
        ("Café résumé", "cafe-resume"),
        ("a" * 200, "a" * 48),
    ],
)
def test_slugify(query: str, slug: str) -> None:
    assert report_view.slugify(query) == slug
    assert report_view.report_filename(query) == f"researchiq-{slug}.md"


def test_markdown_export_has_title_and_trailing_newline() -> None:
    out = report_view.build_markdown_export("  Solar   power ", "\n## A\ntext\n\n")

    assert out == "# Solar power\n\n## A\ntext\n"


def test_coverage_label() -> None:
    assert report_view.coverage_label(4, 1) == "4 of 5 sources read"
    assert report_view.coverage_label(1, 0) == "1 of 1 source read"
    assert report_view.coverage_label(0, 0) == "No sources"


@pytest.mark.parametrize(
    ("ua", "mobile"),
    [
        ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148", True),
        ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit Mobile Safari", True),
        ("Mozilla/5.0 (Linux; Android 13; SM-X700) AppleWebKit Safari", False),
        ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120", False),
        ("", False),
        (None, False),
    ],
)
def test_looks_mobile(ua: str | None, mobile: bool) -> None:
    assert report_view.looks_mobile(ua) is mobile


def test_every_status_has_a_hint() -> None:
    for status in (None, 422, 429, 500, 502, 503, 504, 418):
        assert report_view.error_hint(status)


# --- HTML safety ------------------------------------------------------------

XSS = '<script>alert(1)</script><img src=x onerror=alert(2)>"\''


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: set[str] = set()
        self.attrs: set[str] = set()

    def handle_starttag(self, tag, attrs):  # type: ignore[no-untyped-def]
        self.tags.add(tag)
        self.attrs.update(name for name, _ in attrs)


OWN_TAGS = {"div", "span", "a", "h2", "dl", "dt", "dd"}
OWN_ATTRS = {"class", "id", "href", "target", "rel", "aria-label", "aria-hidden", "role"}


def _no_live_markup(fragment: str) -> bool:
    """True when parsing yields only our own tags/attributes (nothing injected)."""
    parser = _Tags()
    parser.feed(fragment)
    return parser.tags <= OWN_TAGS and parser.attrs <= OWN_ATTRS


def test_source_card_escapes_hostile_content() -> None:
    source = {"number": 3, "title": XSS, "url": "https://example.com/?q=" + '"onmouseover="x', "status": "extracted"}

    card = report_view.source_card_html(source)

    assert _no_live_markup(card)
    assert 'id="source-3"' in card
    assert '"onmouseover="' not in card


def test_source_card_has_no_link_for_unsafe_url() -> None:
    card = report_view.source_card_html(
        {"number": 1, "title": "T", "url": "javascript:alert(1)", "status": "extracted"}
    )

    assert "href=" not in card
    assert "javascript" not in card


def test_source_card_links_safely_and_clamps_nothing_in_markup() -> None:
    card = report_view.source_card_html(SOURCES[0])

    assert 'href="https://www.example.com/a"' in card
    assert 'rel="noopener noreferrer"' in card
    assert "example.com" in card and "\n" not in card


def test_cards_are_ordered_by_number_and_exclude_failed() -> None:
    html = report_view.source_cards_html(list(reversed(SOURCES)))

    assert html.index('id="source-1"') < html.index('id="source-2"')
    assert "failed.example.org" not in html


def test_failed_group_counts_and_escapes() -> None:
    sources = SOURCES + [{"number": None, "title": XSS, "url": "nope", "status": "failed"}]

    html = report_view.failed_sources_html(sources)

    assert "Could not be read · 2" in html
    assert "failed.example.org" in html
    assert _no_live_markup(html)
    assert report_view.failed_sources_html(SOURCES[:1]) == ""


def test_heading_notice_and_run_details_escape() -> None:
    for fragment in (
        report_view.section_heading_html(1, XSS),
        report_view.notice_html(XSS, XSS, kind="<bad>"),
        report_view.run_details_html(1, 2, XSS, XSS),
    ):
        assert _no_live_markup(fragment)
        assert "\n" not in fragment
    assert report_view.section_heading_html(3, "Risks").startswith('<h2 class="riq-h2"><span>03</span>')
    assert "riq-notice-error" in report_view.notice_html("m", kind="<bad>")


# --- theme and globe --------------------------------------------------------


def test_css_is_one_block_without_blank_lines_or_emoji_shortcodes() -> None:
    css = theme.build_css()

    assert "\n" not in css
    assert css.startswith("@import url(")
    assert not re.search(r":[A-Za-z0-9_+\-]+:", css)
    assert "unsafe" not in css


def test_css_uses_the_approved_palette() -> None:
    css = theme.build_css()

    for value in ("#0A0F1A", "#22D3EE", "#0F1623", "#1E2A3D", "#E6EDF7"):
        assert value in css


def test_globe_is_self_contained_and_has_reduced_motion_fallback() -> None:
    html = globe.interactive_globe_html()

    assert 'getContext("webgl"' in html
    assert "prefers-reduced-motion: reduce" in html
    assert 'aria-hidden="true"' in html and 'class="globe-fallback"' in html
    assert "gl.drawArrays(gl.POINTS" in html
    assert "__LAND_DOTS__" not in html
    assert "https://" not in html and "<script src=" not in html


def test_globe_land_points_are_valid_and_have_provenance() -> None:
    project_root = Path(__file__).parents[2]
    points = json.loads((project_root / "frontend/globe_land_dots.json").read_text())

    assert len(points) > 10_000 and len(points) % 2 == 0
    assert all(math.isfinite(value) for value in points)
    assert all(-180 <= points[index] <= 180 for index in range(0, len(points), 2))
    assert all(-90 <= points[index] <= 90 for index in range(1, len(points), 2))
    notice = (project_root / "frontend/globe_data_notice.txt").read_text()
    assert "public domain" in notice.lower()
    assert "ca96624a56bd078437bca8184e78163e5039ad19" in notice
