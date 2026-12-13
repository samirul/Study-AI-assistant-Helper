"""Database models for uploaded PDF documents."""

import uuid
from datetime import datetime

from sqlalchemy import TIMESTAMP, Column, text
from sqlmodel import Field, SQLModel


class OCRPdfUpload(SQLModel, table=True):
    """Store metadata for an uploaded PDF document."""

    __tablename__ = "ocr_pdf_upload"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, nullable=False)
    title: str = Field(nullable=False)
    file_name: str = Field(nullable=False)
    file_path: str = Field(nullable=False)
    created_at: datetime = Field(
        sa_column=Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))
    )


__all__ = ["OCRPdfUpload"]