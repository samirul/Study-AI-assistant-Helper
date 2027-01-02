from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from study_ai_assistant_helper.app.features.pdf_upload_scanner import pdf_extraction


def test_rendered_page_exists_until_ocr_finishes(monkeypatch, tmp_path: Path) -> None:
    page_path = tmp_path / "page.png"
    Image.new("RGB", (20, 20), "white").save(page_path)

    def convert_from_path(
        _pdf_file: str,
        *,
        output_folder: str,
        **_kwargs: object,
    ) -> list[str]:
        rendered_page = Path(output_folder) / page_path.name
        rendered_page.write_bytes(page_path.read_bytes())
        return [str(rendered_page)]

    def chat(**kwargs: object) -> SimpleNamespace:
        messages = kwargs["messages"]
        image_path = Path(messages[0]["images"][0])
        assert image_path.is_file()
        return SimpleNamespace(
            message=SimpleNamespace(content="recognized text")
        )

    monkeypatch.setattr(pdf_extraction, "convert_from_path", convert_from_path)
    monkeypatch.setattr(pdf_extraction.ollama, "chat", chat)

    extractor = pdf_extraction.PDFExtraction(pdf_file="scan.pdf", max_height=20)
    assert extractor.extract_pdf_pages() == ["recognized text"]
