import uuid
from sqlalchemy import desc
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from study_ai_assistant_helper.app.features.pdf_upload_scanner.models import OCRData, OCRPdfUpload

async def get_upload(session: AsyncSession, upload_id: uuid.UUID) -> OCRPdfUpload | None:
    """Fetch a single upload by primary key."""
    result = await session.exec(select(OCRPdfUpload).where(OCRPdfUpload.id == upload_id))
    return result.first()


async def list_uploads(session: AsyncSession) -> list[OCRPdfUpload]:
    """Return all recorded uploads, newest first."""
    result = await session.exec(select(OCRPdfUpload).order_by(desc(OCRPdfUpload.created_at)))
    return list(result.all())

async def get_data(
    session: AsyncSession, pdf_title_id: uuid.UUID, page: int | None = None
) -> OCRData | None:
    """Return a requested OCR page, or the first page when no page is specified."""
    statement = select(OCRData).where(OCRData.title_id == pdf_title_id)
    if page is not None:
        statement = statement.where(OCRData.page == page)
    result = await session.exec(statement.order_by(col(OCRData.page)))
    return result.first()


__all__ = ["get_upload", "list_uploads", "get_data"]