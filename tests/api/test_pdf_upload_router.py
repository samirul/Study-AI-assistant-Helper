"""HTTP-level tests for the PDF upload router."""

import io
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from study_ai_assistant_helper.app.db.session import get_session
from study_ai_assistant_helper.app.features.pdf_upload import router as pdf_router
from study_ai_assistant_helper.app.features.pdf_upload.models import OCRPdfUpload


def make_pdf() -> bytes:
    """Create a minimal valid PDF payload for multipart upload requests."""
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    content = io.BytesIO()
    writer.write(content)
    return content.getvalue()


def make_record(
    *,
    title: str = "Study notes",
    file_name: str = "notes.pdf",
) -> OCRPdfUpload:
    """Build upload metadata with all fields required by the response schema."""
    return OCRPdfUpload(
        id=uuid.uuid4(),
        title=title,
        file_name=file_name,
        file_path="/private/uploads/notes.pdf",
        created_at=datetime.now(timezone.utc),
    )


def make_client() -> TestClient:
    """Create an isolated app with a fake session dependency."""
    app = FastAPI()
    app.include_router(pdf_router.router)

    async def override_session() -> Any:
        """Yield a harmless fake session for endpoints patched in each test."""
        yield object()

    app.dependency_overrides[get_session] = override_session
    return TestClient(app)


def test_upload_endpoint_uses_utility_and_returns_public_schema(monkeypatch: Any) -> None:
    """Pass multipart fields to the utility and omit the local storage path."""
    record = make_record()
    captured: dict[str, Any] = {}

    async def fake_upload_pdf(
        session: Any,
        *,
        title: str,
        file_name: str,
        content: Any,
    ) -> OCRPdfUpload:
        """Capture upload arguments and return a stored-record substitute."""
        captured.update(title=title, file_name=file_name, content=content)
        assert session is not None
        return record

    monkeypatch.setattr(pdf_router, "upload_pdf", fake_upload_pdf)
    client = make_client()

    response = client.post(
        "/pdf-uploads",
        data={"title": "Study notes"},
        files={"file": ("notes.pdf", make_pdf(), "application/pdf")},
    )

    assert response.status_code == 201
    assert response.json() == {
        "id": str(record.id),
        "title": "Study notes",
        "file_name": "notes.pdf",
        "created_at": record.created_at.isoformat().replace("+00:00", "Z"),
    }
    assert "file_path" not in response.json()
    assert captured["title"] == "Study notes"
    assert captured["file_name"] == "notes.pdf"
    assert captured["content"].closed


def test_upload_endpoint_returns_utility_validation_error(monkeypatch: Any) -> None:
    """Preserve the utility's HTTP validation response at the API boundary."""
    from fastapi import HTTPException

    async def reject_upload(*args: Any, **kwargs: Any) -> OCRPdfUpload:
        """Simulate a utility rejection for an invalid PDF."""
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF.")

    monkeypatch.setattr(pdf_router, "upload_pdf", reject_upload)

    response = make_client().post(
        "/pdf-uploads",
        data={"title": "Study notes"},
        files={"file": ("notes.pdf", b"not a PDF", "application/pdf")},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Uploaded file is not a valid PDF."


def test_list_endpoint_returns_public_metadata(monkeypatch: Any) -> None:
    """Return upload records through the public response schema."""
    record = make_record()

    async def fake_list_uploads(session: Any) -> list[OCRPdfUpload]:
        """Return one fake record for the list route."""
        assert session is not None
        return [record]

    monkeypatch.setattr(pdf_router, "list_uploads", fake_list_uploads)
    response = make_client().get("/pdf-uploads")

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["id"] == str(record.id)
    assert "file_path" not in response.json()[0]


def test_detail_endpoint_returns_matching_upload(monkeypatch: Any) -> None:
    """Return a single metadata record for its UUID."""
    record = make_record()

    async def fake_get_upload(session: Any, upload_id: uuid.UUID) -> OCRPdfUpload | None:
        """Return the matching record from the mocked utility."""
        assert session is not None
        assert upload_id == record.id
        return record

    monkeypatch.setattr(pdf_router, "get_upload", fake_get_upload)
    response = make_client().get(f"/pdf-uploads/{record.id}")

    assert response.status_code == 200
    assert response.json()["id"] == str(record.id)
    assert "file_path" not in response.json()


def test_detail_endpoint_returns_404_for_missing_upload(monkeypatch: Any) -> None:
    """Return 404 when the metadata utility finds no matching record."""
    async def fake_get_upload(session: Any, upload_id: uuid.UUID) -> None:
        """Simulate an absent upload record."""
        assert session is not None
        return None

    monkeypatch.setattr(pdf_router, "get_upload", fake_get_upload)

    response = make_client().get(f"/pdf-uploads/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json()["detail"] == "PDF upload not found."
