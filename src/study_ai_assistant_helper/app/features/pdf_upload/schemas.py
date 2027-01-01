"""API schemas for PDF upload metadata."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class PdfUploadRead(BaseModel):
    """Public metadata returned for a stored PDF upload."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    file_name: str
    created_at: datetime


__all__ = ["PdfUploadRead"]