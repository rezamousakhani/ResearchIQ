# ResearchIQ

A lightweight AI-powered research intelligence platform. It will research a topic
using web sources and generate structured, source-supported reports with an LLM.

**Status:** The backend research API and Streamlit frontend are available.

## Stack

Python 3.12 · FastAPI · Streamlit · Pydantic · Pytest · HTTPX

## Setup (Windows 11, PowerShell)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
```

## Run

Backend (http://127.0.0.1:8000, docs at `/docs`):

```powershell
python -m app
```

Frontend (http://localhost:8501):

```powershell
streamlit run frontend/app.py
```

Ubuntu VPS (run each command separately; both services stay on loopback):

```bash
PYTHONPATH=backend .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
API_BASE_URL=http://127.0.0.1:8000 .venv/bin/python -m streamlit run frontend/app.py --server.address 127.0.0.1 --server.port 8501 --server.headless true
```

## API

`POST /research` with JSON `{"query": "...", "language": "English"}` (`language`:
`English` or `Persian`, default `English`) returns a cited Markdown report, source
metadata and token usage. Requires `LLM_API_KEY`.

## Test

```powershell
pytest
```

## Configuration

Set via environment variables or `.env` (see `.env.example`):
`APP_NAME`, `API_HOST`, `API_PORT`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`.
The frontend backend URL is configured with `API_BASE_URL` (defaults to
`http://127.0.0.1:8000`).

Public-demo protection (in-memory, single process): `DEMO_ENABLED` (kill switch),
`RATE_LIMIT_REQUESTS`, `RATE_LIMIT_WINDOW_SECONDS`, `DAILY_VISITOR_QUOTA`,
`DAILY_LLM_LIMIT`, `COOKIE_SECURE`. `/`, `/health` and the API docs are exempt.

## Layout

```
backend/app/        FastAPI app, config
backend/app/api/    HTTP routes
backend/app/services/  business logic (empty for now)
backend/tests/      pytest tests
frontend/           Streamlit UI
```
