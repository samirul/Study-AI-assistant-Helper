"""Celery tasks for processing PDF uploads."""

import asyncio
import base64
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from sqlmodel import select

from study_ai_assistant_helper.app.db.session import async_engine, async_session_maker
from study_ai_assistant_helper.app.features.pdf_upload_scanner.models import OCRData, OCRPdfUpload, OCRTitle
from study_ai_assistant_helper.app.features.pdf_upload_scanner.pdf_extraction import PDFExtraction
from study_ai_assistant_helper.app.features.pdf_upload_scanner.schemas import (
    PdfUploadRead,
    PdfUploadTaskResult,
)
from study_ai_assistant_helper.app.features.pdf_upload_scanner.utils import upload_pdf as persist_upload
from study_ai_assistant_helper.celery import celery

PDF_UPLOAD_TASK_NAME = "study_ai_assistant_helper.pdf_upload.upload_pdf"
PDF_SCAN_TASK_NAME = "study_ai_assistant_helper.pdf_upload.scan_pdf"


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


async def _process_scan(upload_id: str, unit: int) -> dict[str, str | int]:
    """Extract a stored PDF and commit its title and page OCR data."""
    try:
        if unit < 1:
            raise ValueError("Unit must be a positive integer.")

        parsed_upload_id = UUID(upload_id)
        async with async_session_maker() as session:
            result = await session.exec(
                select(OCRPdfUpload).where(OCRPdfUpload.id == parsed_upload_id)
            )
            upload = result.first()
            if upload is None:
                raise ValueError(f"PDF upload {upload_id} was not found.")

            pdf_path = Path(upload.file_path)
            if not pdf_path.is_file():
                raise FileNotFoundError(f"Uploaded PDF file was not found: {pdf_path}")

            page_texts = await asyncio.to_thread(
                PDFExtraction().extract_pdf_pages,
                str(pdf_path),
            )
            ocr_title = OCRTitle(
                title=upload.title,
                unit=unit,
                created_at=datetime.now(UTC),
            )
            session.add(ocr_title)
            await session.flush()
            session.add_all(
                [
                    OCRData(title_id=ocr_title.id, page=page_number, data=page_text)
                    for page_number, page_text in enumerate(page_texts, start=1)
                ]
            )
            await session.commit()

            return {
                "id": str(ocr_title.id),
                "title": ocr_title.title,
                "unit": ocr_title.unit,
                "pages": len(page_texts),
            }
    finally:
        # Each task runs in a fresh event loop, so pooled connections must not be reused.
        await async_engine.dispose()


@celery.task(name=PDF_UPLOAD_TASK_NAME)
def upload_pdf(title: str, file_name: str, encoded_content: str) -> PdfUploadTaskResult:
    """Persist a PDF and return its public metadata as a JSON-safe record."""
    return asyncio.run(_process_upload(title, file_name, encoded_content))


@celery.task(name=PDF_SCAN_TASK_NAME)
def scan_pdf(upload_id: str, unit: int = 1) -> dict[str, str | int]:
    """Extract a stored PDF and save page OCR results in the database."""
    return asyncio.run(_process_scan(upload_id, unit))


__all__ = ["PDF_UPLOAD_TASK_NAME", "PDF_SCAN_TASK_NAME", "upload_pdf", "scan_pdf"]
