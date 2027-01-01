"""HTTP routes for uploading and querying PDF metadata."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlmodel.ext.asyncio.session import AsyncSession

from study_ai_assistant_helper.app.db.session import get_session
from study_ai_assistant_helper.app.features.pdf_upload.schemas import PdfUploadRead
from study_ai_assistant_helper.app.features.pdf_upload.utils import get_upload, list_uploads, upload_pdf

router = APIRouter(prefix="/pdf-uploads", tags=["PDF uploads"])

SessionDependency = Annotated[AsyncSession, Depends(get_session)]


@router.post("", response_model=PdfUploadRead, status_code=status.HTTP_201_CREATED)
async def create_pdf_upload(
    session: SessionDependency,
    title: Annotated[str, Form(min_length=1, max_length=255)],
    file: Annotated[UploadFile, File(description="PDF document to upload")],
) -> PdfUploadRead:
    """Store a PDF and return its public metadata."""
    try:
        record = await upload_pdf(
            session,
            title=title,
            file_name=file.filename or "",
            content=file.file,
        )
        return PdfUploadRead.model_validate(record)
    finally:
        await file.close()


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


__all__ = ["router"]