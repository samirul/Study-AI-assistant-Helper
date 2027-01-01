import uuid
from sqlalchemy import desc
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from study_ai_assistant_helper.app.features.pdf_upload_scanner.models import OCRPdfUpload

async def get_upload(session: AsyncSession, upload_id: uuid.UUID) -> OCRPdfUpload | None:
    """Fetch a single upload by primary key."""
    result = await session.exec(select(OCRPdfUpload).where(OCRPdfUpload.id == upload_id))
    return result.first()


async def list_uploads(session: AsyncSession) -> list[OCRPdfUpload]:
    """Return all recorded uploads, newest first."""
    result = await session.exec(select(OCRPdfUpload).order_by(desc(OCRPdfUpload.created_at)))
    return list(result.all())


__all__ = ["get_upload", "list_uploads"]