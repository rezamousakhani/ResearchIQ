"""FastAPI application entry point."""

import uvicorn
from fastapi import FastAPI

from app.api.routes import router
from app.config import get_settings


def create_app() -> FastAPI:
    """Build the FastAPI application."""
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version="0.1.0", telemetry={"logs": False})
    app.include_router(router)
    return app


app = create_app()


def run() -> None:
    """Run the API with host and port taken from settings."""
    settings = get_settings()
    uvicorn.run("app.main:app", host=settings.api_host, port=settings.api_port)


if __name__ == "__main__":
    run()
