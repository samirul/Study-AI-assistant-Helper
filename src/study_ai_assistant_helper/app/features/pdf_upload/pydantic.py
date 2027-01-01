"""Pydantic models for PDF upload task results."""

from pydantic import BaseModel


class PdfUploadTaskRecord(BaseModel):
    """JSON-safe public fields for a completed PDF upload."""

    id: str
    title: str
    file_name: str
    created_at: str


class PdfUploadTaskError(BaseModel):
    """HTTP error details for a rejected upload."""

    status_code: int
    detail: str


class PdfUploadTaskFailure(BaseModel):
    """Result envelope for a client-facing upload error."""

    error: PdfUploadTaskError


PdfUploadTaskResult = PdfUploadTaskRecord | PdfUploadTaskFailure
