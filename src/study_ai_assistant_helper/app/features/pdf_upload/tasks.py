"""Celery tasks for processing PDF uploads."""

import asyncio
import base64
from io import BytesIO
from typing import TypedDict

from fastapi import HTTPException

from study_ai_assistant_helper.app.db.session import async_engine, async_session_maker
from study_ai_assistant_helper.app.features.pdf_upload.schemas import PdfUploadRead
from study_ai_assistant_helper.app.features.pdf_upload.utils import upload_pdf as persist_upload
from study_ai_assistant_helper.celery import celery

PDF_UPLOAD_TASK_NAME = "study_ai_assistant_helper.pdf_upload.upload_pdf"


class PdfUploadTaskRecord(TypedDict):
    """JSON-safe public fields for a completed PDF upload."""

    id: str
    title: str
    file_name: str
    created_at: str


class PdfUploadTaskError(TypedDict):
    """HTTP error details for a rejected upload."""

    status_code: int
    detail: str


class PdfUploadTaskFailure(TypedDict):
    """Result envelope for a client-facing upload error."""

    error: PdfUploadTaskError


PdfUploadTaskResult = PdfUploadTaskRecord | PdfUploadTaskFailure


async def _process_upload(title: str, file_name: str, encoded_content: str) -> PdfUploadTaskResult:
    """Persist the decoded PDF and return public metadata or a client error."""
    try:
        content = base64.b64decode(encoded_content, validate=True)
        async with async_session_maker() as session:
            record = await persist_upload(
                session,
                title=title,
                file_name=file_name,
                content=BytesIO(content),
            )
            public_record = PdfUploadRead.model_validate(record)
            return {
                "id": str(public_record.id),
                "title": public_record.title,
                "file_name": public_record.file_name,
                "created_at": public_record.created_at.isoformat(),
            }
    except HTTPException as exc:
        return {
            "error": {
                "status_code": exc.status_code,
                "detail": str(exc.detail),
            }
        }
    finally:
        # Each task runs in a fresh event loop, so pooled connections must not be reused.
        await async_engine.dispose()


@celery.task(name=PDF_UPLOAD_TASK_NAME)
def upload_pdf(title: str, file_name: str, encoded_content: str) -> PdfUploadTaskResult:
    """Persist a PDF and return its public metadata as a JSON-safe record."""
    return asyncio.run(_process_upload(title, file_name, encoded_content))


__all__ = ["PDF_UPLOAD_TASK_NAME", "upload_pdf"]
