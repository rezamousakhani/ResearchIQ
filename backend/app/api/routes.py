"""Core HTTP routes."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import get_settings

router = APIRouter()


class RootResponse(BaseModel):
    name: str
    message: str


class HealthResponse(BaseModel):
    status: str


@router.get("/", response_model=RootResponse)
def read_root() -> RootResponse:
    """Return basic service information."""
    return RootResponse(
        name=get_settings().app_name,
        message="ResearchIQ API is running.",
    )


@router.get("/health", response_model=HealthResponse)
def read_health() -> HealthResponse:
    """Liveness probe."""
    return HealthResponse(status="ok")
