from typing import Any
import io
import os
import base64
import cv2
import numpy as np
from pypdf import PdfReader
import pytesseract
from PIL import Image
from PIL.ImageFile import ImageFile
from pdf2image import convert_from_path
from pdf2image.exceptions import (
    PDFInfoNotInstalledError,
    PDFPageCountError,
    PDFPopplerTimeoutError,
    PDFSyntaxError,
)


class PDFExtraction:  # pylint: disable=too-few-public-methods
    """Extract text and image data from PDF documents."""
    def __init__(self) -> None:
        self.image = Image
        self.convert_from_path = convert_from_path
        self.image_color_code = "RGB"
        self.pytesseract = pytesseract
        self.poppler_path = None

    def __preprocess_image_for_ocr(self, pil_image: Image.Image) -> Image.Image:
        """
            Enhances a PIL Image using OpenCV to maximize Tesseract OCR accuracy.
        """
        rgb_img: Image.Image = pil_image.convert(self.image_color_code)
        img_np: np.ndarray = np.array(rgb_img)
        gray: np.ndarray = cv2.cvtColor(img_np, cv2.COLOR_RGB2GRAY)  # pylint: disable=no-member

        # Upscale small images so Tesseract can read fine text
        height, width = gray.shape
        if height < 1000 or width < 1000:
            gray = cv2.resize(gray, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC) # pylint: disable=no-member

        denoised: np.ndarray = cv2.medianBlur(gray, 3) # pylint: disable=no-member
        _, thresh = cv2.threshold(denoised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU) # pylint: disable=no-member

        return self.image.fromarray(thresh)


    def __run_accurate_ocr(self, pil_image: Image.Image, lang: str ="eng") -> str:
        """
            Runs preprocessed PIL image through pytesseract.
        """
        cleaned_img: Image.Image = self.__preprocess_image_for_ocr(pil_image)
        custom_config = r"--oem 3 --psm 3"
        result: bytes | dict[str, bytes | str] | str = self.pytesseract.image_to_string(cleaned_img, lang=lang, config=custom_config)
        if isinstance(result, dict):
            result = result.get("text", "")
            if isinstance(result, list):
                result = " ".join(str(item) for item in result)
        return str(result).strip()


    def __resize_image_for_display(self, pil_image: Image.Image, max_dim: int) -> Image.Image:
        """Copy an image and limit its dimensions for display."""
        resized_image = pil_image.copy()
        if resized_image.width > max_dim or resized_image.height > max_dim:
            resized_image.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        return resized_image

    def __prepare_image_for_jpeg(self, pil_image: Image.Image) -> Image.Image:
        """Convert an image to RGB, placing transparent pixels on white."""
        if pil_image.mode in ("RGBA", "P", "LA"):
            background = Image.new("RGB", pil_image.size, (255, 255, 255))
            if pil_image.mode == "P":
                pil_image = pil_image.convert("RGBA")
            background.paste(pil_image, mask=pil_image.split()[-1])
            return background

        if pil_image.mode != self.image_color_code:
            return pil_image.convert(self.image_color_code)
        return pil_image

    def __encode_jpeg_data_uri(self, pil_image: Image.Image, quality: int) -> str:
        """Encode a PIL image as a JPEG data URI."""
        buffer = io.BytesIO()
        pil_image.save(buffer, format="JPEG", quality=quality, optimize=True)
        encoded_image = base64.b64encode(buffer.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{encoded_image}"

    def __pil_to_base64_data_uri(
        self,
        pil_image: Image.Image,
        max_dim: int = 1400,
        quality: int = 75,
    ) -> str:
        """Resize and compress an image into a lightweight JPEG data URI."""
        resized_image = self.__resize_image_for_display(pil_image, max_dim)
        jpeg_image = self.__prepare_image_for_jpeg(resized_image)
        return self.__encode_jpeg_data_uri(jpeg_image, quality)


    def __extract_page_links(self, page: Any) -> list[str]:
        """Collect URI links from a PDF page's annotations."""
        links: list[str] = []
        annotations: Any | None = page.get("/Annots")
        if annotations is not None:
            annotations = annotations.get_object()
        if isinstance(annotations, list):
            for annotation in annotations:
                action = annotation.get_object().get("/A", {})
                if "/URI" in action:
                    links.append(str(action["/URI"]))
        return links

    def __extract_page_images(
        self,
        page: Any,
        page_num: int,
        ocr_lang: str,
        include_base64_images: bool,
    ) -> tuple[list[dict[str, str]], list[str]]:
        """Extract images from a page, optionally adding OCR and image data."""
        embedded_images: list[dict[str, str]] = []
        image_ocr_texts: list[str] = []

        for image_index, image_file in enumerate(page.images, start=1):
            try:
                pil_image: ImageFile = Image.open(io.BytesIO(image_file.data))

                if pil_image.width < 40 or pil_image.height < 40:
                    continue

                ocr_text = self.__run_accurate_ocr(pil_image, lang=ocr_lang)
                if ocr_text:
                    image_ocr_texts.append(ocr_text)

                image_entry = {
                    "image_name": f"page_{page_num}_img_{image_index}_{image_file.name}",
                    "dimensions": f"{pil_image.width}x{pil_image.height}",
                    "ocr_text": ocr_text,
                }
                if include_base64_images:
                    image_entry["data_uri"] = self.__pil_to_base64_data_uri(pil_image)

                embedded_images.append(image_entry)
            except (OSError, ValueError, pytesseract.TesseractError) as error:
                print(f"  [!] Skipped image {image_index} on page {page_num}: {error}")

        return embedded_images, image_ocr_texts

    def __extract_full_page_ocr(
        self,
        pdf_path: str,
        page_num: int,
        native_text: str,
        image_ocr_texts: list[str],
        ocr_lang: str,
    ) -> str:
        """Run OCR on a rendered page when native and image text are sparse."""
        extracted_text = f"{native_text}\n" + "\n".join(image_ocr_texts)
        if len(extracted_text.strip()) >= 30:
            return ""

        try:
            poppler_options: dict[str, Any] = (
                {"poppler_path": self.poppler_path}
                if self.poppler_path is not None
                else {}
            )
            if rendered_pages := convert_from_path(
                pdf_path,
                dpi=300,
                first_page=page_num,
                last_page=page_num,
                **poppler_options,
            ):
                return self.__run_accurate_ocr(rendered_pages[0], lang=ocr_lang)
        except (
            OSError,
            ValueError,
            pytesseract.TesseractError,
            PDFInfoNotInstalledError,
            PDFPageCountError,
            PDFPopplerTimeoutError,
            PDFSyntaxError,
        ) as error:
            print(f"  [!] Full-page OCR failed on page {page_num}: {error}")
        return ""

    def __extract_page_data(
        self,
        page: Any,
        page_num: int,
        pdf_path: str,
        ocr_lang: str,
        include_base64_images: bool,
    ) -> dict[str, Any]:
        """Extract and combine the text and image data for one PDF page."""
        native_text = (page.extract_text(extraction_mode="layout") or "").strip()
        links = self.__extract_page_links(page)
        embedded_images, image_ocr_texts = self.__extract_page_images(
            page,
            page_num,
            ocr_lang,
            include_base64_images,
        )
        full_page_ocr = self.__extract_full_page_ocr(
            pdf_path,
            page_num,
            native_text,
            image_ocr_texts,
            ocr_lang,
        )

        text_parts = [
            part
            for part in (native_text, "\n".join(image_ocr_texts), full_page_ocr)
            if part
        ]
        merged_page_text = "\n\n".join(text_parts).strip()

        return {
            "page_number": page_num,
            "native_text": native_text,
            "links": links,
            "embedded_images": embedded_images,
            "full_page_ocr": full_page_ocr,
            "merged_page_text": merged_page_text,
        }

    def __extract_all_from_pdf(
        self,
        pdf_path: str,
        ocr_lang: str = "eng",
        include_base64_images: bool = True,
    ) -> tuple[str, list[str]]:
        """Extract text from every PDF page and return it with page boundaries."""
        reader = PdfReader(pdf_path)
        if reader.is_encrypted:
            reader.decrypt("")

        document_data: dict[str, Any] = {
            "file_name": os.path.basename(pdf_path),
            "total_pages": len(reader.pages),
            "metadata": {},
            "form_fields": {},
            "pages": [],
            "combined_full_text": "",
        }
        if reader.metadata:
            document_data["metadata"] = {
                key.lstrip("/"): str(value)
                for key, value in reader.metadata.items()
            }
        if form_fields := reader.get_form_text_fields():
            document_data["form_fields"] = form_fields

        page_text_chunks: list[str] = []
        page_texts: list[str] = []
        for page_num, page in enumerate(reader.pages, start=1):
            page_data = self.__extract_page_data(
                page,
                page_num,
                pdf_path,
                ocr_lang,
                include_base64_images,
            )
            document_data["pages"].append(page_data)
            page_texts.append(page_data["merged_page_text"])
            page_text_chunks.append(
                f"--- PAGE {page_num} ---\n{page_data['merged_page_text']}"
            )

        document_data["combined_full_text"] = "\n\n".join(page_text_chunks)
        return document_data["combined_full_text"], page_texts

    def extract_pdf_data(
        self,
        pdf_path: str,
        ocr_lang: str = "eng",
        include_base64_images: bool = True,
    ) -> str:
        """Extract text and image data from a PDF file."""
        combined_text, _ = self.__extract_all_from_pdf(
            pdf_path,
            ocr_lang,
            include_base64_images,
        )
        return combined_text

    def extract_pdf_pages(
        self,
        pdf_path: str,
        ocr_lang: str = "eng",
        include_base64_images: bool = False,
    ) -> list[str]:
        """Extract OCR text separately for each PDF page."""
        _, page_texts = self.__extract_all_from_pdf(
            pdf_path,
            ocr_lang,
            include_base64_images,
        )
        return page_texts