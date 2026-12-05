"""FastAPI application entry point."""

import uvicorn
from fastapi import FastAPI

from app.api.protection import install_protection
from app.api.research import router as research_router
from app.api.routes import router
from app.config import Settings, get_settings
from app.services.usage import UsageLimiter


def create_app(
    settings: Settings | None = None, limiter: UsageLimiter | None = None
) -> FastAPI:
    """Build the FastAPI application (settings and limiter are injectable for tests)."""
    settings = settings or get_settings()
    app = FastAPI(title=settings.app_name, version="0.1.0", telemetry={"logs": False})
    install_protection(app, limiter or UsageLimiter(settings), settings)
    app.include_router(router)
    app.include_router(research_router)
    return app


app = create_app()


def run() -> None:
    """Run the API with host and port taken from settings."""
    settings = get_settings()
    uvicorn.run("app.main:app", host=settings.api_host, port=settings.api_port)


if __name__ == "__main__":
    run()
