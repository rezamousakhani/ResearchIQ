![ResearchIQ — a dotted digital globe](docs/images/Hero.jpg)

# ResearchIQ

ResearchIQ turns a topic into a structured Markdown brief grounded in web pages
the application can extract.

[![MIT License](https://img.shields.io/badge/License-MIT-22D3EE?style=flat)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Framework-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Streamlit](https://img.shields.io/badge/Streamlit-UI-FF4B4B?logo=streamlit&logoColor=white)](https://streamlit.io/)

I built ResearchIQ to bring search, source reading, and report drafting into one
reviewable workflow. It returns a concise starting point with numbered
references and links to the original pages. It does not guarantee accuracy or
verify claims on its own.

## Project overview

Research often starts with a pile of search results and several pages to read.
ResearchIQ gathers a small set of relevant pages, extracts their readable
content, and asks a configured language model to organize that material into a
report. The source list stays alongside the report so readers can check the
underlying pages.

The banner above is generated brand artwork, not a screenshot of the running
application. No product screenshot is included here.

## Current features

- Web search through `ddgs`, with result normalization, duplicate filtering,
  unsafe URL filtering, and bounded fallback queries when no usable results are
  found.
- Static page extraction with HTTPX and BeautifulSoup. The extractor does not
  run JavaScript.
- Structured Markdown reports generated from extracted source material, with
  sections for the executive summary, findings, opportunities, risks, outlook,
  and references.
- Source metadata, numbered citations, and links from report citations to
  source cards.
- Partial-source-failure handling: failed pages are shown separately, and
  successful pages can still be used. If no page can be extracted, report
  generation stops.
- Visitor rate limits, daily quotas, a global daily LLM-call budget, and a
  configurable demo kill switch.
- Markdown report download.
- Responsive Streamlit interface with loading and error states.
- A custom animated dotted globe rendered with WebGL and a Canvas fallback.
  The globe is decorative; it does not represent live searches or research
  activity.

## How it works

1. A user submits a topic through the Streamlit interface.
2. The FastAPI backend searches through `ddgs` and normalizes the results.
3. The backend attempts to fetch and extract readable content from up to five
   pages. Individual extraction failures do not stop the rest of the run.
4. The topic, source titles and URLs, and extracted page text are sent to the
   configured OpenAI-compatible language-model API. Search-result snippets are
   not included in the report prompt.
5. The model drafts a structured report with numbered source references.
6. The frontend displays the report, citation links, source statuses, and
   available token usage. Readers can download the report as Markdown.

## Architecture

```mermaid
flowchart LR
    User[User] --> UI[Streamlit Frontend]
    UI -->|POST /research| API
    subgraph Backend["FastAPI backend operations"]
        API[FastAPI Backend]
        Search["Search Provider<br/>(ddgs)"]
        Extract["Page Extraction<br/>(HTTPX + BeautifulSoup)"]
        API -->|Search query| Search
        Search -->|Normalized results and source URLs| Extract
    end
    Extract -->|Topic, source metadata, and extracted page content| LLM["Configured OpenAI-compatible LLM API"]
    LLM -->|Generated report text| API
    API --> Report[Structured Markdown Report]
    Report -->|Report JSON| UI
    UI --> User
```

## Technology

| Technology | Role |
| --- | --- |
| Python | Application language; Python 3.12 or newer is required. |
| FastAPI | Research and health API. |
| Streamlit | User interface and report presentation. |
| Pydantic Settings | Typed backend configuration from environment variables or `.env`. |
| HTTPX | Page fetching, frontend-to-backend requests, and LLM API calls. |
| BeautifulSoup | Parsing static HTML and extracting page text. |
| `ddgs` | Web search provider client. |
| Uvicorn | ASGI server used to run the FastAPI application. |
| `pytest` | Unit and API tests. |

The globe uses local JavaScript, WebGL, Canvas, and land-point data; it does not
load a JavaScript framework or globe library from a CDN. The interface's
Inter and JetBrains Mono fonts are requested from Google Fonts, with system
font fallbacks.

## Project structure

```text
backend/
  app/
    api/                 Research, health, and visitor-protection routes
    services/            Search, extraction, research, LLM, reports, and limits
    config.py            Backend settings
    main.py              FastAPI application and entry point
  tests/                 Backend, API, and frontend-helper tests
frontend/
  app.py                 Streamlit page and API integration
  report_view.py         Report formatting and source-link helpers
  theme.py               Interface styling
  globe.py               Interactive globe component
  globe_land_dots.json   Local land-point data for the globe
  globe_data_notice.txt  Separate globe-data provenance notice
docs/
  images/
    Hero.jpg             README banner artwork
    Social-Preview.jpg   GitHub social-preview artwork
.streamlit/
  config.toml            Streamlit theme
.env.example             Backend configuration template
pyproject.toml           Package metadata and dependencies
README.md
LICENSE
```

## Requirements and installation

These instructions use Ubuntu or another Linux shell. The backend and frontend
run as separate processes.

### 1. Clone the repository

```bash
git clone https://github.com/rezamousakhani/ResearchIQ.git
cd ResearchIQ
```

### 2. Create and activate a virtual environment

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

### 3. Install the project and development dependencies

```bash
python -m pip install -e ".[dev]"
```

### 4. Create the local backend configuration file

```bash
cp -n .env.example .env
```

### 5. Configure the required credential

```bash
# Edit .env and set LLM_API_KEY using your preferred editor.
# Keep the credential private and do not commit .env.
```

### 6. Start the backend in terminal one

From the project directory:

```bash
source .venv/bin/activate
python -m app
```

### 7. Start the frontend in terminal two

```bash
source .venv/bin/activate
streamlit run frontend/app.py
```

The frontend reads `API_BASE_URL` from the Streamlit process environment when
you need to point it at a backend other than its built-in local development
default. Do not place credentials in this setting.

## Configuration

Backend settings are loaded from environment variables or the repository's
`.env` file. `.env.example` lists the supported backend variable names. The
frontend reads `API_BASE_URL` from its own process environment; it does not
load `.env` directly.

| Variable | Purpose |
| --- | --- |
| `APP_NAME` | FastAPI application name. |
| `API_HOST` | Backend bind host. |
| `API_PORT` | Backend listening port. |
| `LLM_BASE_URL` | Base URL for the configured OpenAI-compatible API. |
| `LLM_API_KEY` | Secret credential for the language-model provider. |
| `LLM_MODEL` | Model identifier sent to that provider. |
| `DEMO_ENABLED` | Enables or disables protected demo routes. |
| `RATE_LIMIT_REQUESTS` | Request limit per visitor within the rate-limit window. |
| `RATE_LIMIT_WINDOW_SECONDS` | Length of the short-term rate-limit window. |
| `DAILY_VISITOR_QUOTA` | Request limit per visitor per UTC day. |
| `DAILY_LLM_LIMIT` | Application-wide LLM-call limit per UTC day. |
| `COOKIE_SECURE` | Controls whether the visitor cookie uses the Secure attribute. |
| `API_BASE_URL` | Backend base URL read by the Streamlit process. |

The variable names and purposes are listed here without publishing environment
values or provider endpoints. Never commit `.env` or place an API key in source
control.

## API overview

### `POST /research`

Request body:

| Field | Type | Behavior |
| --- | --- | --- |
| `query` | string | Required, trimmed, and limited to 1–300 characters. |
| `language` | string | Optional; defaults to English. English and Persian are supported; `Farsi` is accepted as an alias. |

A successful response contains:

- `query`, `language`, and `report_markdown`.
- `extracted_sources` and `failed_sources` counts.
- `sources`, with each source's nullable citation `number`, `title`, `url`, and `status` (`extracted` or `failed`).
- `usage`, which is `null` when the provider does not report token counts; otherwise it can contain `prompt_tokens`, `completion_tokens`, and `total_tokens`.

If no source page can be extracted, the API returns HTTP 422 and does not ask
the LLM to write a report without source material. Invalid requests and
unsupported languages also return HTTP 422. Search or LLM provider failures
return HTTP 502, provider timeouts return HTTP 504, and report-construction
errors can return HTTP 500. Visitor limits can return HTTP 429; unavailable or
disabled report generation can return HTTP 503.

### `GET /health`

Returns a small liveness response with a `status` field. The root route (`/`)
returns basic service information.

## Limitations and data handling

- Search providers and source websites can be unavailable, rate-limited, or
  block automated requests. Search results and extraction coverage are not
  guaranteed.
- Extraction handles static HTML, XHTML, and plain text; it does not execute
  JavaScript or render browser-only pages.
- Generated claims and citations are not independently fact-checked. Review
  important statements against the linked source pages.
- The research topic is sent to the search provider. The topic, source
  metadata, and extracted page content are sent to the configured LLM provider.
  Avoid submitting confidential material.
- Visitor limits and the LLM-call budget are held in memory per process. They
  reset when the process restarts and are not shared across multiple processes.
- There are no user accounts, database, or persistent research history.
- The frontend is English-only. The API can generate reports in English or
  Persian.

## Tests

Run the test suite from the repository root with:

```bash
pytest
```

Tests cover configuration, search normalization and fallback behavior, static
page extraction and failure handling, report generation and language handling,
API responses, usage protections, and frontend report helpers. Network and
provider behavior is tested with mocks where appropriate. The project does not
currently include browser end-to-end tests.

## License

ResearchIQ is licensed under the [MIT License](LICENSE).

The globe land-point data is derived from Natural Earth data, which is in the
public domain. Its provenance is recorded separately in
[`frontend/globe_data_notice.txt`](frontend/globe_data_notice.txt). The
project's MIT license does not change the provenance or licensing terms of
third-party data.

---

ResearchIQ is an evolving project. Treat each report as a starting point, and
check the cited pages before relying on its conclusions.
