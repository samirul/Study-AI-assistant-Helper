"""Tests for PDF upload Celery task results."""

import base64
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi import HTTPException

from study_ai_assistant_helper.app.features.pdf_upload import tasks
from study_ai_assistant_helper.app.features.pdf_upload.models import OCRPdfUpload


class FakeSessionContext:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *args: Any) -> None:
        return None


@pytest.fixture
def fake_worker_dependencies(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Replace database and upload operations with isolated test doubles."""
    record = OCRPdfUpload(
        id=uuid.uuid4(),
        title="Study notes",
        file_name="notes.pdf",
        file_path="/private/uploads/notes.pdf",
        created_at=datetime.now(timezone.utc),
    )
    monkeypatch.setattr(tasks, "async_session_maker", FakeSessionContext)

    return {"record": record}


def test_upload_task_returns_json_safe_public_record(
    fake_worker_dependencies: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run upload persistence and return fields accepted by the response schema."""
    record = fake_worker_dependencies["record"]
    captured: dict[str, Any] = {}

    async def fake_persist_upload(
        session: object,
        *,
        title: str,
        file_name: str,
        content: Any,
    ) -> OCRPdfUpload:
        captured.update(title=title, file_name=file_name, content=content.read())
        return record

    monkeypatch.setattr(tasks, "persist_upload", fake_persist_upload)

    result = tasks.upload_pdf.run(
        "Study notes",
        "notes.pdf",
        base64.b64encode(b"%PDF-1.7 test").decode("ascii"),
    )

    assert result == {
        "id": str(record.id),
        "title": "Study notes",
        "file_name": "notes.pdf",
        "created_at": record.created_at.isoformat(),
    }
    assert captured == {
        "title": "Study notes",
        "file_name": "notes.pdf",
        "content": b"%PDF-1.7 test",
    }


def test_upload_task_returns_explicit_http_error(
    fake_worker_dependencies: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Serialize client-facing validation errors instead of losing their status."""
    async def reject_upload(*args: Any, **kwargs: Any) -> OCRPdfUpload:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF.")

    monkeypatch.setattr(tasks, "persist_upload", reject_upload)

    result = tasks.upload_pdf.run("Study notes", "notes.pdf", base64.b64encode(b"x").decode("ascii"))

    assert result == {
        "error": {
            "status_code": 400,
            "detail": "Uploaded file is not a valid PDF.",
        }
    }
