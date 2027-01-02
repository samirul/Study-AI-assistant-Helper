"""HTTP routes for uploading and querying PDF metadata."""

import base64
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from starlette.concurrency import run_in_threadpool
from sqlmodel.ext.asyncio.session import AsyncSession

from study_ai_assistant_helper.app.db.session import get_session
from study_ai_assistant_helper.app.features.pdf_upload_scanner.schemas import (
    PdfScanTaskAccepted,
    PdfSingleDataItem,
    PdfUploadRead,
)
from study_ai_assistant_helper.app.features.pdf_upload_scanner.tasks import (
    PDF_SCAN_TASK_NAME,
    PDF_UPLOAD_TASK_NAME,
)
from study_ai_assistant_helper.app.features.pdf_upload_scanner.queries import(
    get_upload, list_uploads, get_data)
from study_ai_assistant_helper.celery import celery

router = APIRouter(prefix="/pdf", tags=["PDF uploads"])

SessionDependency = Annotated[AsyncSession, Depends(get_session)]


@router.post("", response_model=PdfUploadRead, status_code=status.HTTP_201_CREATED)
async def create_pdf_upload(
    title: Annotated[str, Form(min_length=1, max_length=255)],
    file: Annotated[UploadFile, File(description="PDF document to upload")],
    unit: Annotated[int, Form(ge=1)] = 1,
) -> PdfUploadRead:
    """Store a PDF, queue its scan, and return its public metadata."""
    try:
        content = base64.b64encode(await file.read()).decode("ascii")
        task_result = await run_in_threadpool(
            celery.send_task,
            PDF_UPLOAD_TASK_NAME,
            args=(title, file.filename or "", content),
        )
        record = await run_in_threadpool(task_result.get)
        if "error" in record:
            error = record["error"]
            raise HTTPException(
                status_code=error["status_code"],
                detail=error["detail"],
            )
        await _queue_pdf_scan(UUID(record["id"]), unit)
        return PdfUploadRead.model_validate(record)
    finally:
        await file.close()


async def _queue_pdf_scan(upload_id: UUID, unit: int) -> str:
    """Queue a PDF scan and return its Celery task identifier."""
    task_result = await run_in_threadpool(
        celery.send_task,
        PDF_SCAN_TASK_NAME,
        args=(str(upload_id), unit),
    )
    return task_result.id


@router.post(
    "/document-scans/{upload_id}",
    response_model=PdfScanTaskAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def queue_pdf_scan(
    upload_id: UUID,
    session: SessionDependency,
    unit: Annotated[int, Query(ge=1)] = 1,
) -> PdfScanTaskAccepted:
    """Queue OCR for a previously uploaded PDF."""
    record = await get_upload(session, upload_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF upload not found.")
    task_id = await _queue_pdf_scan(upload_id, unit)
    return PdfScanTaskAccepted(task_id=task_id)


@router.get("", response_model=list[PdfUploadRead])
async def read_pdf_uploads(session: SessionDependency) -> list[PdfUploadRead]:
    """Return metadata for all uploaded PDFs, newest first."""
    records = await list_uploads(session)
    return [PdfUploadRead.model_validate(record) for record in records]


@router.get("/{upload_id}", response_model=PdfUploadRead)
async def read_pdf_upload(upload_id: UUID, session: SessionDependency) -> PdfUploadRead:
    """Return metadata for one PDF upload or respond with 404."""
    record = await get_upload(session, upload_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF upload not found.")
    return PdfUploadRead.model_validate(record)

@router.get("/data/{pdf_id}", response_model=PdfSingleDataItem)
async def pdf_data(
    pdf_id: UUID,
    session: SessionDependency,
    q: Annotated[int | None, Query(ge=1)] = None,
) -> PdfSingleDataItem:
    """Return extracted data for a PDF file, optionally filtered by unit."""
    record = await get_data(session, pdf_id, q)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file is not found.")
    return PdfSingleDataItem.model_validate(record)




__all__ = ["router"]