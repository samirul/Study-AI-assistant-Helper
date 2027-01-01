"""API schemas for PDF upload metadata and for PDF upload task results"""

from datetime import datetime
from typing import TypedDict
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class PdfUploadRead(BaseModel):
    """Public metadata returned for a stored PDF upload."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    file_name: str
    created_at: datetime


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


class PdfScanTaskAccepted(BaseModel):
    """Celery task identifier returned after queuing a PDF scan."""

    task_id: str


PdfUploadTaskResult = PdfUploadTaskRecord | PdfUploadTaskFailure


class PdfSingleDataItem(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id : UUID
    title_id: UUID
    page: int
    data: str

__all__ = ["PdfUploadRead", "PdfUploadTaskResult", "PdfScanTaskAccepted", "PdfSingleDataItem"]