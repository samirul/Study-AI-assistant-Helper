"""Pytest coverage for PDF upload utility behavior."""

import asyncio
import io
import logging
import os
import threading
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from pypdf import PdfWriter
from sqlalchemy.exc import SQLAlchemyError

from study_ai_assistant_helper.app.features.pdf_upload import utils
from study_ai_assistant_helper.app.features.pdf_upload.models import OCRPdfUpload


def make_pdf(page_count: int = 1) -> bytes:
    """Create an in-memory PDF with the requested number of blank pages."""
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=72, height=72)
    content = io.BytesIO()
    writer.write(content)
    return content.getvalue()


class QueryResult:
    def __init__(self, rows: list[Any]) -> None:
        """Store fake query rows for session-result tests."""
        self.rows = rows

    def all(self) -> list[Any]:
        """Return every fake result row."""
        return self.rows

    def first(self) -> Any | None:
        """Return the first fake result row, if present."""
        return self.rows[0] if self.rows else None


class FakeSession:
    def __init__(
        self,
        *,
        rows: list[Any] | None = None,
        fail_flush: bool = False,
        fail_refresh: bool = False,
        fail_commit: bool = False,
        fail_rollback: bool = False,
    ) -> None:
        """Configure fake database results and optional failure points."""
        self.rows = rows or []
        self.fail_flush = fail_flush
        self.fail_refresh = fail_refresh
        self.fail_commit = fail_commit
        self.fail_rollback = fail_rollback
        self.added: list[Any] = []
        self.calls: list[str] = []

    def add(self, record: Any) -> None:
        """Record a model added to the fake session."""
        self.calls.append("add")
        self.added.append(record)

    async def flush(self) -> None:
        """Record a flush and optionally simulate its failure."""
        self.calls.append("flush")
        if self.fail_flush:
            raise RuntimeError("flush failed")

    async def refresh(self, record: Any) -> None:
        """Record a refresh and optionally simulate its failure."""
        self.calls.append("refresh")
        if self.fail_refresh:
            raise RuntimeError("refresh failed")

    async def commit(self) -> None:
        """Record a commit and optionally simulate an ambiguous failure."""
        self.calls.append("commit")
        if self.fail_commit:
            raise RuntimeError("commit outcome unknown")

    async def rollback(self) -> None:
        """Record a rollback and optionally raise a database error."""
        self.calls.append("rollback")
        if self.fail_rollback:
            raise SQLAlchemyError("rollback failed")

    async def exec(self, statement: Any) -> QueryResult:
        """Return the configured rows for a database query."""
        self.calls.append("exec")
        return QueryResult(self.rows)


@pytest.mark.parametrize("file_name", ["document.pdf", "DOCUMENT.PDF", "folder/report.pdf"])
def test_validate_pdf_name_accepts_pdf_extensions(file_name: str) -> None:
    """Accept PDF filenames regardless of case or supplied path components."""
    utils._validate_pdf_name(file_name)


@pytest.mark.parametrize("file_name", ["", "  ", "document.txt", "document.pdf.exe"])
def test_validate_pdf_name_rejects_invalid_names(file_name: str) -> None:
    """Reject blank names and filenames without a PDF extension."""
    with pytest.raises(HTTPException) as raised:
        utils._validate_pdf_name(file_name)

    assert raised.value.status_code == 400


def test_sanitize_file_name_removes_path_and_unsafe_characters() -> None:
    """Strip path components and replace unsafe filename characters."""
    assert utils._sanitize_file_name(r"..\folder\bad:name.pdf") == "bad_name.pdf"


def test_sanitize_file_name_respects_full_filename_byte_limit() -> None:
    """Keep the UUID-prefixed filename within the filesystem byte limit."""
    file_name = f"{'é' * 200}.pdf"

    storage_path = utils._build_storage_path(file_name)

    assert len(storage_path.name.encode("utf-8")) <= utils._MAX_STORAGE_FILENAME_BYTES
    assert storage_path.name.endswith(".pdf")


def test_build_storage_path_uses_unique_uuid_prefix() -> None:
    """Generate distinct paths with UUID prefixes for equal input names."""
    first = utils._build_storage_path("document.pdf")
    second = utils._build_storage_path("document.pdf")

    assert first != second
    assert first.name.endswith("_document.pdf")
    assert len(first.name.split("_", maxsplit=1)[0]) == 32


def test_truncate_utf8_does_not_split_multibyte_character() -> None:
    """Truncate encoded text without returning a partial UTF-8 character."""
    assert utils._truncate_utf8("aéz", 2) == "a"


def test_validate_pdf_header_accepts_pdf_header() -> None:
    """Accept a stream beginning with the PDF signature."""
    utils._validate_pdf_header(io.BytesIO(b"%PDF-1.7 data"))


def test_validate_pdf_header_rejects_other_content() -> None:
    """Reject content that does not begin with the PDF signature."""
    with pytest.raises(HTTPException) as raised:
        utils._validate_pdf_header(io.BytesIO(b"not pdf"))

    assert raised.value.status_code == 400


def test_validate_pdf_file_accepts_readable_pdf() -> None:
    """Accept a readable PDF with at least one page."""
    utils._validate_pdf_file(io.BytesIO(make_pdf()))


def test_validate_pdf_file_rejects_empty_document() -> None:
    """Reject a PDF that contains no pages."""
    with pytest.raises(HTTPException) as raised:
        utils._validate_pdf_file(io.BytesIO(make_pdf(page_count=0)))

    assert raised.value.status_code == 400


def test_validate_pdf_content_enforces_page_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject a readable PDF when its page count exceeds the configured limit."""
    destination = tmp_path / "many-pages.pdf"
    destination.write_bytes(make_pdf(page_count=2))
    monkeypatch.setattr(utils, "_MAX_PDF_PAGES", 1)

    with pytest.raises(HTTPException) as raised:
        utils._validate_pdf_content(destination)

    assert raised.value.status_code == 413


def test_validate_pdf_file_honors_cancellation() -> None:
    """Stop PDF validation when the cancellation event is already set."""
    cancellation = threading.Event()
    cancellation.set()

    with pytest.raises(utils._UploadCancelledError):
        utils._validate_pdf_file(io.BytesIO(make_pdf()), cancellation)


def test_copy_upload_stream_copies_content() -> None:
    """Copy all bytes from the upload stream to the destination stream."""
    output = io.BytesIO()

    utils._copy_upload_stream(io.BytesIO(b"small"), output)

    assert output.getvalue() == b"small"


def test_copy_upload_stream_rejects_oversized_content(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject streams whose total size exceeds the configured upload limit."""
    monkeypatch.setattr(utils, "_MAX_UPLOAD_BYTES", 4)

    with pytest.raises(HTTPException) as raised:
        utils._copy_upload_stream(io.BytesIO(b"12345"), io.BytesIO())

    assert raised.value.status_code == 413


def test_copy_upload_stream_honors_cancellation() -> None:
    """Stop copying when the cancellation event is already set."""
    cancellation = threading.Event()
    cancellation.set()

    with pytest.raises(utils._UploadCancelledError):
        utils._copy_upload_stream(io.BytesIO(b"data"), io.BytesIO(), cancellation)


def test_remove_incomplete_upload_removes_file(tmp_path: Path) -> None:
    """Delete a partial upload left behind by a failed operation."""
    destination = tmp_path / "partial.pdf"
    destination.write_bytes(b"partial")

    utils._remove_incomplete_upload(destination)

    assert not destination.exists()


def test_remove_incomplete_upload_logs_cleanup_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Log an error if deleting an incomplete upload fails."""
    destination = tmp_path / "partial.pdf"
    destination.write_bytes(b"partial")
    original_unlink = Path.unlink

    def failing_unlink(path: Path, *args: Any, **kwargs: Any) -> None:
        """Raise for the target path and delegate all other unlinks."""
        if path == destination:
            raise OSError("permission denied")
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", failing_unlink)

    with caplog.at_level(logging.ERROR, logger=utils.__name__):
        utils._remove_incomplete_upload(destination)

    assert "Failed to remove incomplete PDF upload" in caplog.text


def test_stream_to_disk_sync_validates_and_writes_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Write a valid PDF to disk through the synchronous stream helper."""
    destination = tmp_path / "valid.pdf"
    monkeypatch.setattr(utils, "_UPLOADS_DIR", tmp_path)

    utils._stream_to_disk_sync(io.BytesIO(make_pdf()), destination)

    assert destination.read_bytes().startswith(b"%PDF-")


def test_stream_to_disk_sync_cleans_invalid_upload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove a stored file when PDF validation rejects its contents."""
    destination = tmp_path / "invalid.pdf"
    monkeypatch.setattr(utils, "_UPLOADS_DIR", tmp_path)

    with pytest.raises(HTTPException):
        utils._stream_to_disk_sync(io.BytesIO(b"not pdf"), destination)

    assert not destination.exists()


def test_stream_to_disk_sync_preserves_existing_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Avoid overwriting or deleting a file that already exists."""
    destination = tmp_path / "existing.pdf"
    destination.write_bytes(b"preserve")
    monkeypatch.setattr(utils, "_UPLOADS_DIR", tmp_path)

    with pytest.raises(FileExistsError):
        utils._stream_to_disk_sync(io.BytesIO(make_pdf()), destination)

    assert destination.read_bytes() == b"preserve"


@pytest.mark.asyncio
async def test_stream_to_disk_runs_writer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the synchronous writer through its async wrapper."""
    destination = tmp_path / "valid.pdf"
    monkeypatch.setattr(utils, "_UPLOADS_DIR", tmp_path)

    await utils._stream_to_disk(io.BytesIO(make_pdf()), destination)

    assert destination.is_file()


@pytest.mark.asyncio
async def test_stream_to_disk_cancellation_waits_and_removes_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Wait for a cancelled worker and remove its incomplete upload."""
    started = threading.Event()
    release = threading.Event()

    class BlockingStream:
        def read(self, size: int = -1) -> bytes:
            """Pause the worker so the test can cancel the active upload."""
            started.set()
            release.wait(timeout=5)
            return make_pdf()

    destination = tmp_path / "cancelled.pdf"
    monkeypatch.setattr(utils, "_UPLOADS_DIR", tmp_path)
    task = asyncio.create_task(utils._stream_to_disk(BlockingStream(), destination))
    assert await asyncio.to_thread(started.wait, 2)

    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert not destination.exists()


@pytest.mark.parametrize(
    ("title", "expected"),
    [("  Notes  ", "Notes"), ("Title", "Title")],
)
def test_validate_title_normalizes_nonempty_title(title: str, expected: str) -> None:
    """Trim surrounding whitespace while preserving valid title text."""
    assert utils._validate_title(title) == expected


@pytest.mark.parametrize("title", ["", "   "])
def test_validate_title_rejects_empty_title(title: str) -> None:
    """Reject titles that are empty or contain only whitespace."""
    with pytest.raises(HTTPException) as raised:
        utils._validate_title(title)

    assert raised.value.status_code == 400


def test_validate_title_rejects_long_title(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject titles longer than the configured maximum."""
    monkeypatch.setattr(utils, "_MAX_TITLE_LENGTH", 3)

    with pytest.raises(HTTPException) as raised:
        utils._validate_title("long")

    assert raised.value.status_code == 400


@pytest.mark.asyncio
async def test_store_uploaded_file_validates_and_stores(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validate a PDF filename and return its stored upload path."""
    destination = tmp_path / "stored.pdf"
    calls: list[tuple[Any, Any]] = []
    monkeypatch.setattr(utils, "_build_storage_path", lambda name: destination)

    async def fake_stream(stream: Any, path: Path) -> None:
        """Record the stream call and create the simulated stored file."""
        calls.append((stream, path))
        path.write_bytes(make_pdf())

    monkeypatch.setattr(utils, "_stream_to_disk", fake_stream)
    content = io.BytesIO(b"upload")

    stored_path = await utils._store_uploaded_file("document.pdf", content)

    assert stored_path == destination
    assert calls == [(content, destination)]


@pytest.mark.asyncio
async def test_store_uploaded_file_returns_generic_error_for_storage_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Return a generic server error when writing the upload fails."""
    monkeypatch.setattr(utils, "_build_storage_path", lambda name: Path("upload.pdf"))

    async def fail_stream(stream: Any, path: Path) -> None:
        """Simulate an internal filesystem failure."""
        raise OSError("private filesystem detail")

    monkeypatch.setattr(utils, "_stream_to_disk", fail_stream)

    with pytest.raises(HTTPException) as raised:
        await utils._store_uploaded_file("document.pdf", io.BytesIO())

    assert raised.value.status_code == 500
    assert raised.value.detail == "Failed to store uploaded file."
    assert "private" not in raised.value.detail


@pytest.mark.asyncio
async def test_rollback_and_remove_file_cleans_file_after_rollback_error(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Remove the uploaded file even when database rollback fails."""
    destination = tmp_path / "upload.pdf"
    destination.write_bytes(b"data")
    session = FakeSession(fail_rollback=True)

    with caplog.at_level(logging.ERROR, logger=utils.__name__):
        await utils._rollback_and_remove_file(session, destination)

    assert not destination.exists()
    assert "Failed to roll back PDF upload transaction" in caplog.text


@pytest.mark.asyncio
async def test_rollback_transaction_logs_sqlalchemy_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Log SQLAlchemy errors raised while rolling back a transaction."""
    with caplog.at_level(logging.ERROR, logger=utils.__name__):
        await utils._rollback_transaction(FakeSession(fail_rollback=True))  # type: ignore[arg-type]

    assert "Failed to roll back PDF upload transaction" in caplog.text


def test_remove_orphaned_upload_file_deletes_old_unreferenced_file(tmp_path: Path) -> None:
    """Delete an old upload file that has no corresponding database reference."""
    candidate = tmp_path / f"{'a' * 32}_orphan.pdf"
    candidate.write_bytes(b"orphan")
    os.utime(candidate, (1, 1))

    removed = utils._remove_orphaned_upload_file(candidate, set(), older_than=2)

    assert removed is True
    assert not candidate.exists()


def test_remove_orphaned_upload_file_keeps_recent_referenced_and_unrelated_files(
    tmp_path: Path,
) -> None:
    """Keep upload files that are recent, referenced, or not UUID-named uploads."""
    referenced = tmp_path / f"{'a' * 32}_referenced.pdf"
    referenced.write_bytes(b"referenced")
    os.utime(referenced, (1, 1))
    recent = tmp_path / f"{'b' * 32}_recent.pdf"
    recent.write_bytes(b"recent")
    unrelated = tmp_path / "unrelated.pdf"
    unrelated.write_bytes(b"unrelated")

    assert utils._remove_orphaned_upload_file(referenced, {referenced.resolve()}, 2) is False
    assert utils._remove_orphaned_upload_file(recent, set(), 2) is False
    assert utils._remove_orphaned_upload_file(unrelated, set(), 2) is False
    assert referenced.exists()
    assert recent.exists()
    assert unrelated.exists()


def test_remove_orphaned_upload_files_returns_number_removed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Count and remove eligible orphan files from the local uploads directory."""
    orphan = tmp_path / f"{'a' * 32}_orphan.pdf"
    orphan.write_bytes(b"orphan")
    os.utime(orphan, (1, 1))
    monkeypatch.setattr(utils, "_UPLOADS_DIR", tmp_path)

    removed = utils._remove_orphaned_upload_files(set(), older_than=2)

    assert removed == 1
    assert not orphan.exists()


@pytest.mark.asyncio
async def test_cleanup_orphaned_uploads_queries_references_and_removes_orphan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Load database references and remove only eligible orphaned upload files."""
    orphan = tmp_path / f"{'a' * 32}_orphan.pdf"
    orphan.write_bytes(b"orphan")
    os.utime(orphan, (1, 1))
    referenced = tmp_path / f"{'b' * 32}_referenced.pdf"
    referenced.write_bytes(b"referenced")
    os.utime(referenced, (1, 1))
    session = FakeSession(rows=[str(referenced.resolve())])
    monkeypatch.setattr(utils, "_UPLOADS_DIR", tmp_path)
    monkeypatch.setattr(utils, "_ORPHAN_FILE_GRACE_SECONDS", 60 * 60)

    removed = await utils.cleanup_orphaned_uploads(session)  # type: ignore[arg-type]

    assert removed == 1
    assert not orphan.exists()
    assert referenced.exists()
    assert session.calls == ["exec"]


@pytest.mark.asyncio
async def test_save_upload_record_commits_prepared_record(tmp_path: Path) -> None:
    """Flush, refresh, and commit the upload metadata in order."""
    storage_path = tmp_path / "upload.pdf"
    session = FakeSession()

    record = await utils._save_upload_record(
        session,  # type: ignore[arg-type]
        title="Title",
        file_name="upload.pdf",
        storage_path=storage_path,
    )

    assert isinstance(record, OCRPdfUpload)
    assert record.title == "Title"
    assert record.file_name == "upload.pdf"
    assert Path(record.file_path) == storage_path
    assert session.calls == ["add", "flush", "refresh", "commit"]


@pytest.mark.parametrize("failure", ["flush", "refresh"])
@pytest.mark.asyncio
async def test_save_upload_record_preparation_failure_rolls_back_and_removes_file(
    tmp_path: Path,
    failure: str,
) -> None:
    """Rollback and remove the file if metadata preparation fails."""
    storage_path = tmp_path / "upload.pdf"
    storage_path.write_bytes(make_pdf())
    session = FakeSession(fail_flush=failure == "flush", fail_refresh=failure == "refresh")

    with pytest.raises(HTTPException) as raised:
        await utils._save_upload_record(
            session,  # type: ignore[arg-type]
            title="Title",
            file_name="upload.pdf",
            storage_path=storage_path,
        )

    assert raised.value.status_code == 500
    assert session.calls[-1] == "rollback"
    assert "commit" not in session.calls
    assert not storage_path.exists()


@pytest.mark.asyncio
async def test_save_upload_record_commit_failure_preserves_file(tmp_path: Path) -> None:
    """Preserve the file when commit failure leaves its outcome ambiguous."""
    storage_path = tmp_path / "upload.pdf"
    storage_path.write_bytes(make_pdf())
    session = FakeSession(fail_commit=True)

    with pytest.raises(HTTPException) as raised:
        await utils._save_upload_record(
            session,  # type: ignore[arg-type]
            title="Title",
            file_name="upload.pdf",
            storage_path=storage_path,
        )

    assert raised.value.status_code == 500
    assert storage_path.exists()
    assert session.calls[-1] == "rollback"


@pytest.mark.asyncio
async def test_upload_pdf_validates_stores_and_records(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validate inputs, store a valid PDF, and persist its upload record."""
    monkeypatch.setattr(utils, "_UPLOADS_DIR", tmp_path)
    session = FakeSession()

    record = await utils.upload_pdf(
        session,  # type: ignore[arg-type]
        title="  Notes  ",
        file_name="folder/notes.pdf",
        content=io.BytesIO(make_pdf()),
    )

    assert record.title == "Notes"
    assert record.file_name == "notes.pdf"
    assert Path(record.file_path).is_file()
    assert session.calls == ["add", "flush", "refresh", "commit"]


@pytest.mark.asyncio
async def test_upload_pdf_rejects_invalid_file_name_before_writing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject invalid filenames before creating files or touching the session."""
    monkeypatch.setattr(utils, "_UPLOADS_DIR", tmp_path)
    session = FakeSession()

    with pytest.raises(HTTPException) as raised:
        await utils.upload_pdf(
            session,  # type: ignore[arg-type]
            title="Notes",
            file_name="notes.txt",
            content=io.BytesIO(make_pdf()),
        )

    assert raised.value.status_code == 400
    assert list(tmp_path.iterdir()) == []
    assert session.calls == []


@pytest.mark.asyncio
async def test_get_upload_returns_matching_result() -> None:
    """Return the matching upload record from the query result."""
    upload_id = uuid.uuid4()
    record = OCRPdfUpload(id=upload_id, title="Title", file_name="file.pdf", file_path="path")

    result = await utils.get_upload(FakeSession(rows=[record]), upload_id)  # type: ignore[arg-type]

    assert result is record


@pytest.mark.asyncio
async def test_get_upload_returns_none_when_no_record_exists() -> None:
    """Return None when the upload query has no matching row."""
    result = await utils.get_upload(FakeSession(), uuid.uuid4())  # type: ignore[arg-type]

    assert result is None


@pytest.mark.asyncio
async def test_list_uploads_returns_all_records() -> None:
    """Return all upload records yielded by the database query."""
    records = [
        OCRPdfUpload(title="First", file_name="first.pdf", file_path="first"),
        OCRPdfUpload(title="Second", file_name="second.pdf", file_path="second"),
    ]

    result = await utils.list_uploads(FakeSession(rows=records))  # type: ignore[arg-type]

    assert result == records
