import uuid
from datetime import datetime

from sqlalchemy import TIMESTAMP, Column, text
from sqlmodel import Field, Relationship, SQLModel


class OCRTitle(SQLModel, table=True):
    __tablename__ = "ocr_title"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, nullable=False)
    title: str = Field(nullable=False)
    unit: int = Field(nullable=False)
    created_at: datetime = Field(
        sa_column=Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))
    )
    ocr_data: list["OCRData"] = Relationship(
        back_populates="ocr_title",
        sa_relationship_kwargs={"order_by": "OCRData.page"},
    )


class OCRData(SQLModel, table=True):
    __tablename__ = "ocr_data"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, nullable=False)
    title_id: uuid.UUID = Field(
        foreign_key="ocr_title.id",
        ondelete="CASCADE",
        nullable=False,
    )
    page: int = Field(nullable=False)
    data: str = Field(nullable=False)
    ocr_title: OCRTitle = Relationship(back_populates="ocr_data")


__all__ = ["OCRData", "OCRTitle"]
