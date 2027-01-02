"""Aggregate routers for version 1 API endpoints."""

from fastapi import APIRouter

from study_ai_assistant_helper.app.features.pdf_upload_scanner.router import (
    router as pdf_upload_router,
)

router = APIRouter(prefix="/api/v1")
router.include_router(pdf_upload_router)


@router.get("/health")
async def health() -> dict[str, str]:
    """Return the API health status."""
    return {"status": "API is up and running and healthy!"}


__all__ = ["router"]
