"""Render PDF pages and extract their text with Ollama OCR."""

from collections.abc import Iterator
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

import ollama
from PIL import Image
from pdf2image import convert_from_path


class PDFExtraction:
    """Render PDF pages, split them into regions, and extract OCR text."""

    def __init__(self, pdf_file: str, max_height: int = 1600, overlap: int = 100) -> None:
        """Initialize extraction settings for a PDF.

        Args:
            pdf_file: Path to the PDF to process.
            max_height: Maximum image height per OCR region, in pixels.
            overlap: Number of pixels shared between adjacent regions.
        """
        self.image = Image
        self.max_height = max_height
        self.overlap = overlap
        self.pdf_file = pdf_file
        self.model = "glm-ocr"

    def __split_page(self, image: Image.Image) -> Iterator[tuple[int, int, Image.Image]]:
        """Split a page image into overlapping OCR regions.

        Args:
            image: Rendered PDF page image.

        Yields:
            Tuples of the region number, total region count, and cropped image.
        """
        region_count = max(1, ceil(image.height / self.max_height))
        region_height = ceil(image.height / region_count)

        for region_index in range(region_count):
            top = max(0, region_index * region_height - self.overlap)
            bottom = min(image.height, (region_index + 1) * region_height + self.overlap)
            yield region_index + 1, region_count, image.crop((0, top, image.width, bottom))

    def __convert_to_pillow_objects(self, temp_dir: str) -> list[str]:
        """Render the configured PDF into PNG files in a temporary directory.

        Args:
            temp_dir: Directory where the rendered page images are written.

        Returns:
            Paths to the rendered page images, in document order.
        """
        return cast(
            list[str],
            convert_from_path(
                self.pdf_file,
                dpi=200,
                fmt="png",
                output_folder=temp_dir,
                paths_only=True

            )
        )

    def __get_page_regions(
        self, image_path: str
    ) -> list[tuple[int, int, Image.Image]]:
        """Load a rendered page and split it into OCR regions.

        Args:
            image_path: Path to a rendered page image.

        Returns:
            Tuples of the region number, total region count, and cropped image.
        """
        with self.image.open(image_path) as page_image:
            return list(self.__split_page(page_image))

    def __save_region(
        self,
        region: Image.Image,
        temp_dir: str,
        page_number: int,
        region_number: int,
    ) -> Path:
        """Save one cropped region to the temporary working directory.

        Args:
            region: Cropped page region to save.
            temp_dir: Directory where the image file is written.
            page_number: One-based page number for the output filename.
            region_number: One-based region number for the output filename.

        Returns:
            Path to the saved region image.
        """
        region_filename = f"page_{page_number}_region_{region_number}.png"
        region_path = Path(temp_dir) / region_filename
        region.save(region_path)
        return region_path

    def __process_region(
        self,
        region_path: Path,
        region_number: int,
        region_count: int,
        page_number: int,
    ) -> str:
        """Run OCR on one region and return the recognized text.

        Args:
            region_path: Path to the region image.
            region_number: One-based position of this region on the page.
            region_count: Total number of regions on the page.
            page_number: One-based page number containing the region.

        Returns:
            Text recognized in the region.
        """
        ocr_response = self.__ocr_data_extraction(
            region_path,
            region_number,
            region_count,
            page_number,
        )
        return ocr_response.message.content

    def __process_page(
        self, image_path: str, temp_dir: str, page_number: int
    ) -> str:
        """Extract and combine OCR text from all regions of one page.

        Args:
            image_path: Path to the rendered page image.
            temp_dir: Directory used to save temporary region images.
            page_number: One-based page number.

        Returns:
            OCR text for the page, with region text in reading order.
        """
        page_regions = self.__get_page_regions(image_path)
        region_texts: list[str] = []
        for region_number, region_count, region in page_regions:
            region_path = self.__save_region(
                region,
                temp_dir,
                page_number,
                region_number,
            )
            region_texts.append(
                self.__process_region(
                    region_path,
                    region_number,
                    region_count,
                    page_number,
                )
            )
        return "\n".join(region_texts)

    def __processing_pdf_images(self) -> list[str]:
        """Render the PDF and extract one OCR text string per page.

        Temporary rendered pages and region images are removed when processing
        finishes.

        Returns:
            OCR text for each page, in document order.
        """
        page_texts: list[str] = []
        with TemporaryDirectory(prefix="ocr-pillow-obj-") as temp_dir:
            page_images = self.__convert_to_pillow_objects(temp_dir)
            page_texts.extend(
                self.__process_page(image_path, temp_dir, page_number)
                for page_number, image_path in enumerate(page_images, start=1)
            )
        return page_texts


    def __build_ocr_prompt(
        self,
        region_number: int,
        region_count: int,
        page_number: int,
    ) -> str:
        """Build instructions identifying an OCR region's reading context.

        Args:
            region_number: One-based position of this region on its page.
            region_count: Total number of regions on the page.
            page_number: One-based page number containing the region.

        Returns:
            Prompt requesting verbatim text and table extraction as Markdown.
        """
        return (
            f"This is region {region_number} of {region_count}, "
            f"read from top to bottom, on page {page_number}. "
            "Extract every visible word and table row as Markdown. "
            "Do not summarize or omit text."
        )

    def __ocr_data_extraction(
        self,
        region_path: Path,
        region_number: int,
        region_count: int,
        page_number: int,
    ):
        """Request OCR text for a region image from the configured Ollama model.

        Args:
            region_path: Path to the region image.
            region_number: One-based position of this region on the page.
            region_count: Total number of regions on the page.
            page_number: One-based page number containing the region.

        Returns:
            The response returned by ``ollama.chat``.
        """
        prompt = self.__build_ocr_prompt(
            region_number,
            region_count,
            page_number,
        )
        user_message = {
            "role": "user",
            "content": prompt,
            "images": [str(region_path)],
        }
        options = {
            "repeat_penalty": 1.15,
            "repeat_last_n": 64,
            "temperature": 0.2,
            "num_ctx": 8192,
            "num_predict": 2048,
        }

        return ollama.chat(
            model=self.model,
            messages=[user_message],
            options=options,
        )

    def extract_pdf_pages(self):
        """Extract text from every page of the configured PDF.

        Returns:
            OCR text for each page, in document order.
        """
        return self.__processing_pdf_images()