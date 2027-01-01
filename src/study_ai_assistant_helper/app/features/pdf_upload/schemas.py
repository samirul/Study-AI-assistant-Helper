"""API schemas for PDF upload metadata and for PDF upload task results"""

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


class PdfUploadTaskRecord(BaseModel):
    """JSON-safe public fields for a completed PDF upload."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    file_name: str
    created_at: datetime


class PdfUploadTaskError(BaseModel):
    """HTTP error details for a rejected upload."""

    model_config = ConfigDict(from_attributes=True)

    status_code: int
    detail: str


class PdfUploadTaskFailure(BaseModel):
    """Result envelope for a client-facing upload error."""

    model_config = ConfigDict(from_attributes=True)

    error: PdfUploadTaskError


PdfUploadTaskResult = PdfUploadTaskRecord | PdfUploadTaskFailure


__all__ = ["PdfUploadRead", "PdfUploadTaskResult"]