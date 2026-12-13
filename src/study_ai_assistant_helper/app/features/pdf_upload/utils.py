"""Utilities for handling PDF uploads.

This module provides the high-level :func:`upload_pdf` entry point that
validates an incoming PDF, persists it to local storage, and records the
upload metadata in the database using the ``OCRPdfUpload`` model.
"""

import asyncio
import logging
import re
import threading
import time
import uuid
from pathlib import Path
from typing import BinaryIO

from fastapi import HTTPException
from pypdf import PdfReader
from sqlalchemy import desc
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from study_ai_assistant_helper.app.features.pdf_upload.models import OCRPdfUpload

logger = logging.getLogger(__name__)

# Base directory where uploaded PDF files are stored. Created on demand.
_UPLOADS_DIR = Path("uploads").resolve()

# Upper bound on the size of a single uploaded PDF (25 MiB by default).
_MAX_UPLOAD_BYTES = 25 * 1024 * 1024
_MAX_PDF_PAGES = 500
_MAX_CONCURRENT_PDF_PARSERS = 2
_ORPHAN_FILE_GRACE_SECONDS = 24 * 60 * 60
_MAX_TITLE_LENGTH = 255
_MAX_STORAGE_FILENAME_BYTES = 255
_STORAGE_PREFIX_LENGTH = 33  # 32 UUID hex characters and an underscore.

# Only PDF files are accepted.
_ALLOWED_EXTENSIONS = {".pdf"}

# Prevent control characters and unsafe path separators in persisted names.
_UNSAFE_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_STORAGE_FILE_PATTERN = re.compile(r"^[0-9a-f]{32}_.+")
_PDF_PARSE_SLOTS = threading.BoundedSemaphore(_MAX_CONCURRENT_PDF_PARSERS)


class _UploadCancelledError(Exception):
    """Signal cooperative cancellation to the upload worker thread."""


def _validate_pdf_name(file_name: str) -> None:
    """Raise if the supplied file name is not a PDF."""
    if not file_name or not file_name.strip():
        raise HTTPException(status_code=400, detail="File name must not be empty.")

    ext = Path(file_name).suffix.lower()
    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Only PDF files are allowed. Got extension: {ext!r}",
        )


def _sanitize_file_name_basename(file_name: str) -> str:
    """Strip path components and unsafe characters from a client filename."""
    basename = file_name.strip().replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    return _UNSAFE_NAME_CHARS.sub("_", basename).strip(" .") or "upload.pdf"


def _truncate_utf8(value: str, max_bytes: int) -> str:
    """Truncate text to a byte limit without leaving partial UTF-8 characters."""
    return value.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")


def _fit_filename_to_storage_limit(file_name: str) -> str:
    """Trim a sanitized basename to fit alongside the UUID storage prefix."""
    max_name_bytes = _MAX_STORAGE_FILENAME_BYTES - _STORAGE_PREFIX_LENGTH
    suffix = Path(file_name).suffix
    stem = file_name[: -len(suffix)] if suffix else file_name

    max_stem_bytes = max_name_bytes - len(suffix.encode("utf-8"))
    if max_stem_bytes < 0:
        suffix = ".pdf"
        stem = "upload"
        max_stem_bytes = max_name_bytes - len(suffix.encode("utf-8"))

    truncated_stem = _truncate_utf8(stem, max_stem_bytes) or "upload"
    return f"{truncated_stem}{suffix}"


def _sanitize_file_name(file_name: str) -> str:
    """Return a safe basename that fits with the UUID storage prefix."""
    safe_basename = _sanitize_file_name_basename(file_name)
    return _fit_filename_to_storage_limit(safe_basename)


def _build_storage_path(file_name: str) -> Path:
    """Return a collision-safe storage path for an uploaded PDF.

    A fresh UUID is prepended to the sanitized file name so two uploads of the
    same file name never overwrite each other.
    """
    safe_name = _sanitize_file_name(file_name)
    return _UPLOADS_DIR / f"{uuid.uuid4().hex}_{safe_name}"


def _validate_pdf_header(pdf_file: BinaryIO) -> None:
    """Raise if the file does not start with the PDF header."""
    if pdf_file.read(5) != b"%PDF-":
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF.")


def _validate_pdf_file(pdf_file: BinaryIO, cancellation: threading.Event | None = None) -> None:
    """Validate the contents of an open PDF file."""
    _validate_pdf_header(pdf_file)
    pdf_file.seek(0)
    reader = PdfReader(pdf_file, strict=False)
    page_count = len(reader.pages)
    if page_count < 1:
        raise HTTPException(status_code=400, detail="Uploaded PDF contains no readable pages.")
    if page_count > _MAX_PDF_PAGES:
        raise HTTPException(
            status_code=413,
            detail=f"PDF exceeds maximum allowed page count of {_MAX_PDF_PAGES}.",
        )
    if cancellation is not None and cancellation.is_set():
        raise _UploadCancelledError


def _validate_pdf_content(destination: Path, cancellation: threading.Event | None = None) -> None:
    """Validate that stored bytes are a readable PDF."""
    try:
        if cancellation is not None and cancellation.is_set():
            raise _UploadCancelledError
        with _PDF_PARSE_SLOTS:
            if cancellation is not None and cancellation.is_set():
                raise _UploadCancelledError
            with destination.open("rb") as pdf_file:
                _validate_pdf_file(pdf_file, cancellation)
    except HTTPException:
        raise
    except _UploadCancelledError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF.") from exc


def _copy_upload_stream(
    stream: BinaryIO,
    output: BinaryIO,
    cancellation: threading.Event | None = None,
) -> None:
    """Copy stream chunks to disk while enforcing the configured size limit."""
    written = 0
    while chunk := stream.read(64 * 1024):
        if cancellation is not None and cancellation.is_set():
            raise _UploadCancelledError
        written += len(chunk)
        if written > _MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"PDF exceeds maximum allowed size of {_MAX_UPLOAD_BYTES} bytes.",
            )
        output.write(chunk)


def _remove_incomplete_upload(destination: Path) -> None:
    """Remove an upload that did not finish, logging cleanup failures."""
    try:
        destination.unlink(missing_ok=True)
    except OSError:
        logger.exception("Failed to remove incomplete PDF upload: %s", destination)


def _stream_to_disk_sync(
    stream: BinaryIO,
    destination: Path,
    cancellation: threading.Event | None = None,
) -> None:
    """Persist and validate a stream, removing its file if processing fails."""
    created = False
    completed = False
    try:
        if cancellation is not None and cancellation.is_set():
            raise _UploadCancelledError
        _UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        output = destination.open("xb")
        created = True
        with output:
            _copy_upload_stream(stream, output, cancellation)
        _validate_pdf_content(destination, cancellation)
        if cancellation is not None and cancellation.is_set():
            raise _UploadCancelledError
        completed = True
    finally:
        if created and not completed:
            _remove_incomplete_upload(destination)


async def _stream_to_disk(stream: BinaryIO, destination: Path) -> None:
    """Run blocking file-stream operations without blocking the event loop."""
    cancellation = threading.Event()
    worker = asyncio.create_task(
        asyncio.to_thread(_stream_to_disk_sync, stream, destination, cancellation)
    )
    try:
        await asyncio.shield(worker)
    except asyncio.CancelledError:
        await _stop_cancelled_upload(worker, cancellation, destination)
        raise


async def _stop_cancelled_upload(
    worker: asyncio.Task[None],
    cancellation: threading.Event,
    destination: Path,
) -> None:
    """Signal the worker to stop and wait for its file cleanup to finish."""
    cancellation.set()
    try:
        await asyncio.shield(worker)
    except _UploadCancelledError:
        pass
    except (HTTPException, OSError):
        logger.exception("PDF upload worker failed while handling request cancellation.")
    else:
        await asyncio.to_thread(_remove_incomplete_upload, destination)


def _validate_title(title: str) -> str:
    """Return a normalized title or reject invalid input."""
    normalized_title = title.strip()
    if not normalized_title:
        raise HTTPException(status_code=400, detail="Title must not be empty.")
    if len(normalized_title) > _MAX_TITLE_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Title exceeds maximum allowed length of {_MAX_TITLE_LENGTH} characters.",
        )
    return normalized_title


async def _store_uploaded_file(file_name: str, content: BinaryIO) -> Path:
    """Validate and persist an upload, translating storage errors to HTTP errors."""
    _validate_pdf_name(file_name)
    storage_path = _build_storage_path(file_name)
    try:
        await _stream_to_disk(content, storage_path)
    except HTTPException:
        raise
    except OSError as exc:
        logger.exception("Failed to store uploaded PDF.")
        raise HTTPException(status_code=500, detail="Failed to store uploaded file.") from exc
    except Exception as exc:
        logger.exception("Unexpected error while storing uploaded PDF.")
        raise HTTPException(status_code=500, detail="Failed to store uploaded file.") from exc
    return storage_path


async def _rollback_and_remove_file(session: AsyncSession, storage_path: Path) -> None:
    """Best-effort cleanup that logs failures without masking the original error."""
    await _rollback_transaction(session)

    try:
        storage_path.unlink(missing_ok=True)
    except OSError:
        logger.exception("Failed to remove PDF after upload transaction failure: %s", storage_path)


async def _rollback_transaction(session: AsyncSession) -> None:
    """Best-effort rollback that logs database errors."""
    try:
        await session.rollback()
    except SQLAlchemyError:
        logger.exception("Failed to roll back PDF upload transaction.")


def _remove_orphaned_upload_files(
    referenced_paths: set[Path],
    older_than: float,
) -> int:
    """Remove old UUID-named upload files that have no database record."""
    if not _UPLOADS_DIR.is_dir():
        return 0

    return sum(
        _remove_orphaned_upload_file(candidate, referenced_paths, older_than)
        for candidate in _UPLOADS_DIR.iterdir()
    )


def _remove_orphaned_upload_file(
    candidate: Path,
    referenced_paths: set[Path],
    older_than: float,
) -> bool:
    """Remove one eligible orphan upload and report whether it was deleted."""
    if candidate.is_symlink() or not candidate.is_file():
        return False
    if not _STORAGE_FILE_PATTERN.match(candidate.name):
        return False

    try:
        if candidate.stat().st_mtime >= older_than:
            return False
        if candidate.resolve() in referenced_paths:
            return False
        candidate.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        logger.exception("Failed to inspect or remove orphaned PDF upload: %s", candidate)
        return False


async def cleanup_orphaned_uploads(session: AsyncSession) -> int:
    """Remove local upload files older than the grace period with no DB row."""
    result = await session.exec(select(OCRPdfUpload.file_path))
    referenced_paths = {Path(file_path).resolve() for file_path in result.all()}
    cutoff = time.time() - _ORPHAN_FILE_GRACE_SECONDS
    removed = await asyncio.to_thread(_remove_orphaned_upload_files, referenced_paths, cutoff)
    if removed:
        logger.info("Removed %d orphaned PDF upload file(s).", removed)
    return removed


async def _save_upload_record(
    session: AsyncSession,
    *,
    title: str,
    file_name: str,
    storage_path: Path,
) -> OCRPdfUpload:
    """Create and commit the upload metadata."""
    record = OCRPdfUpload(
        title=title,
        file_name=file_name,
        file_path=str(storage_path),
    )
    await _prepare_upload_record(session, record, storage_path)
    await _commit_upload_record(session)
    return record


async def _prepare_upload_record(
    session: AsyncSession,
    record: OCRPdfUpload,
    storage_path: Path,
) -> None:
    """Flush and refresh metadata before commit, cleaning up if preparation fails."""
    try:
        session.add(record)
        await session.flush()
        await session.refresh(record)
    except Exception as exc:
        logger.exception("Failed to prepare PDF upload metadata.")
        await _rollback_and_remove_file(session, storage_path)
        raise HTTPException(status_code=500, detail="Failed to record upload.") from exc


async def _commit_upload_record(session: AsyncSession) -> None:
    """Commit prepared metadata without deleting files on ambiguous outcomes."""
    try:
        await session.commit()
    except Exception as exc:
        logger.exception("Failed to record PDF upload metadata.")
        # A failed commit can have an ambiguous outcome if the connection drops.
        # Keep the file so a committed row can never point to a deleted upload.
        await _rollback_transaction(session)
        raise HTTPException(status_code=500, detail="Failed to record upload.") from exc


async def upload_pdf(
    session: AsyncSession,
    *,
    title: str,
    file_name: str,
    content: BinaryIO,
) -> OCRPdfUpload:
    """Persist an uploaded PDF and record its metadata.

    Args:
        session: An active async SQLModel session (e.g. from ``get_session``).
        title: User-supplied title for the document.
        file_name: Original client file name (used only for storage and metadata).
        content: Binary stream of the uploaded PDF (``UploadFile.file`` works).

    Returns:
        The committed :class:`OCRPdfUpload` row.

    Raises:
        HTTPException: If the file is not a PDF, exceeds the size limit, or if
            the database commit fails.
    """
    normalized_title = _validate_title(title)
    sanitized_file_name = _sanitize_file_name(file_name)
    storage_path = await _store_uploaded_file(file_name, content)
    return await _save_upload_record(
        session,
        title=normalized_title,
        file_name=sanitized_file_name,
        storage_path=storage_path,
    )


async def get_upload(session: AsyncSession, upload_id: uuid.UUID) -> OCRPdfUpload | None:
    """Fetch a single upload by primary key."""
    result = await session.exec(select(OCRPdfUpload).where(OCRPdfUpload.id == upload_id))
    return result.first()


async def list_uploads(session: AsyncSession) -> list[OCRPdfUpload]:
    """Return all recorded uploads, newest first."""
    result = await session.exec(select(OCRPdfUpload).order_by(desc(OCRPdfUpload.created_at)))
    return list(result.all())


__all__ = ["upload_pdf", "get_upload", "list_uploads", "cleanup_orphaned_uploads"]
