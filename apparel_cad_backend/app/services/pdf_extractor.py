import os
import cv2
import numpy as np
import pymupdf as fitz
import pytesseract

from app.services.measurement_table_ocr import extract_table_measurements

pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
os.environ["TESSDATA_PREFIX"] = r"C:\Program Files\Tesseract-OCR\tessdata"


def _preprocess(gray: np.ndarray) -> np.ndarray:
    h, w = gray.shape
    if w < 2500:
        scale = 2500 / w
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    processed = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10
    )
    return processed


def _ocr_page(pix) -> str:
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    processed = _preprocess(gray)

    texts = []
    for psm in [11, 4, 3]:
        t = pytesseract.image_to_string(
            processed, lang="eng", config=f"--oem 1 --psm {psm}"
        ).strip()
        texts.append(t)

    table_measurements = extract_table_measurements(processed)
    measurement_text = [
        f"{field.replace('_', ' ')}: {value}"
        for field, value in table_measurements.items()
    ]

    return "\n".join(measurement_text + texts)


def extract_pdf_pages(contents: bytes) -> list[str]:
    document = fitz.open(stream=contents, filetype="pdf")
    pages = []

    try:
        for page_number, page in enumerate(document, start=1):
            text = page.get_text("text").strip()
            if not text or page.get_images(full=True):
                pix = page.get_pixmap(dpi=400)
                ocr_text = _ocr_page(pix)
                if ocr_text:
                    text = "\n".join(part for part in (text, ocr_text) if part)

            pages.append(f"Page {page_number}:\n{text}")
    finally:
        document.close()

    return pages


def extract_pdf_text(contents: bytes) -> str:
    return "\n\n".join(extract_pdf_pages(contents))
