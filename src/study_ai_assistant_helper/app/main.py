"""FastAPI application entry point for the Study AI Assistant Helper."""

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware
from study_ai_assistant_helper.app.config.settings import fast_api_base_settings
from study_ai_assistant_helper.app.db.session import async_engine, async_session_maker
from study_ai_assistant_helper.app.features.pdf_upload_scanner.router import (
    router as pdf_upload_router_scanner
)
from study_ai_assistant_helper.app.features.pdf_upload_scanner.utils import cleanup_orphaned_uploads

logger = logging.getLogger(__name__)


async def _cleanup_pdf_uploads_periodically() -> None:
    """Reconcile stale local upload files with the database."""
    while True:
        try:
            async with async_session_maker() as session:
                await cleanup_orphaned_uploads(session)
        except Exception:
            logger.exception("Failed to reconcile orphaned PDF uploads.")
        await asyncio.sleep(60 * 60)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    """Run upload reconciliation and release database connections on shutdown."""
    cleanup_task = asyncio.create_task(_cleanup_pdf_uploads_periodically())
    try:
        yield
    finally:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass
        await async_engine.dispose()


app = FastAPI(lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=fast_api_base_settings.FAST_API_SECRET_KEY)

origins = ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(pdf_upload_router_scanner)

@app.get("/health")
async def health():
    """Return the API health status."""
    return {"status": "API is up and running and healthy!"}