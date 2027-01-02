"""Tests for persisting page-level OCR results from a Celery scan."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from study_ai_assistant_helper.app.features.pdf_upload_scanner import tasks
from study_ai_assistant_helper.app.features.pdf_upload_scanner import pdf_extraction_backup_not_use
from study_ai_assistant_helper.app.features.pdf_upload_scanner.models import (
    OCRData,
    OCRPdfUpload,
    OCRTitle,
)
from study_ai_assistant_helper.app.features.pdf_upload_scanner.queries import get_data


class _FakeSession:
    def __init__(self, upload: OCRPdfUpload) -> None:
        self.upload = upload
        self.added: list[object] = []
        self.added_many: list[object] = []
        self.committed = False

    async def __aenter__(self) -> "_FakeSession":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def exec(self, _: object) -> SimpleNamespace:
        return SimpleNamespace(first=lambda: self.upload)

    def add(self, record: object) -> None:
        self.added.append(record)

    async def flush(self) -> None:
        return None

    def add_all(self, records: list[object]) -> None:
        self.added_many.extend(records)

    async def commit(self) -> None:
        self.committed = True


def test_extract_pdf_pages_preserves_page_boundaries(monkeypatch) -> None:
    class _FakeReader:
        is_encrypted = False
        pages = [object(), object()]
        metadata = None

        def get_form_text_fields(self) -> None:
            return None

    monkeypatch.setattr(pdf_extraction_backup_not_use, "PdfReader", lambda _: _FakeReader())
    extractor = pdf_extraction_backup_not_use.PDFExtraction()
    monkeypatch.setattr(
        extractor,
        "_PDFExtraction__extract_page_data",
        lambda _, page_num, _pdf_path, _ocr_lang, _include_base64_images: {
            "merged_page_text": f"Page {page_num}"
        },
    )

    assert extractor.extract_pdf_pages("scan.pdf") == ["Page 1", "Page 2"]
    assert extractor.extract_pdf_data("scan.pdf") == "--- PAGE 1 ---\nPage 1\n\n--- PAGE 2 ---\nPage 2"


def test_process_scan_persists_title_and_each_page(monkeypatch, tmp_path: Path) -> None:
    pdf_path = tmp_path / "scan.pdf"
    pdf_path.write_bytes(b"%PDF-test")
    upload = OCRPdfUpload(
        id=uuid4(),
        title="Biology notes",
        file_name="scan.pdf",
        file_path=str(pdf_path),
        created_at=datetime.now(UTC),
    )
    session = _FakeSession(upload)

    class _FakeExtraction:
        def __init__(self, _: str) -> None:
            pass

        def extract_pdf_pages(self) -> list[str]:
            return ["first page text", "second page text"]

    async def dispose_engine() -> None:
        return None

    monkeypatch.setattr(tasks, "async_session_maker", lambda: session)
    monkeypatch.setattr(tasks, "async_engine", SimpleNamespace(dispose=dispose_engine))
    monkeypatch.setattr(tasks, "PDFExtraction", _FakeExtraction)

    result = asyncio.run(tasks._process_scan(str(upload.id), unit=2))

    title = next(record for record in session.added if isinstance(record, OCRTitle))
    page_records = [record for record in session.added_many if isinstance(record, OCRData)]
    assert result == {"id": str(title.id), "title": "Biology notes", "unit": 2, "pages": 2}
    assert [(record.page, record.data) for record in page_records] == [
        (1, "first page text"),
        (2, "second page text"),
    ]
    assert all(record.title_id == title.id for record in page_records)
    assert session.committed


def test_get_data_filters_by_requested_page() -> None:
    pdf_id = uuid4()
    page = OCRData(id=uuid4(), title_id=pdf_id, page=3, data="third page text")

    class _QuerySession:
        statement = None

        async def exec(self, statement: object) -> SimpleNamespace:
            self.statement = statement
            return SimpleNamespace(first=lambda: page)

    session = _QuerySession()
    result = asyncio.run(get_data(session, pdf_id, page=3))

    assert result is page
    compiled_query = session.statement.compile()
    assert "FROM ocr_data" in str(compiled_query)
    assert pdf_id in compiled_query.params.values()
    assert 3 in compiled_query.params.values()
    assert "ORDER BY ocr_data.page" in str(compiled_query)


def test_get_data_returns_first_page_when_page_is_omitted() -> None:
    pdf_id = uuid4()
    page = OCRData(id=uuid4(), title_id=pdf_id, page=1, data="first page text")

    class _QuerySession:
        statement = None

        async def exec(self, statement: object) -> SimpleNamespace:
            self.statement = statement
            return SimpleNamespace(first=lambda: page)

    session = _QuerySession()
    result = asyncio.run(get_data(session, pdf_id))

    assert result is page
    compiled_query = session.statement.compile()
    assert "ocr_data.page =" not in str(compiled_query)
    assert "ORDER BY ocr_data.page" in str(compiled_query)
