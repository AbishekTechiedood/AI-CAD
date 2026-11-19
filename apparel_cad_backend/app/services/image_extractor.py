import os
import cv2
import numpy as np
import pytesseract

from app.services.measurement_table_ocr import extract_table_measurements

pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
os.environ["TESSDATA_PREFIX"] = r"C:\Program Files\Tesseract-OCR\tessdata"


def _scale_for_ocr(gray: np.ndarray) -> np.ndarray:
    h, w = gray.shape
    if w < 2500:
        scale = 2500 / w
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return gray


def _preprocess(gray: np.ndarray) -> np.ndarray:
    gray = _scale_for_ocr(gray)
    return cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10
    )


def extract_image_text(contents: bytes) -> str:
    try:
        image_array = np.frombuffer(contents, dtype=np.uint8)
        image = cv2.imdecode(image_array, cv2.IMREAD_COLOR)

        if image is None:
            raise ValueError("Invalid or unsupported image file")

        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        scaled_gray = _scale_for_ocr(gray)
        processed = _preprocess(scaled_gray)

        # Base text for non-table fields
        text = pytesseract.image_to_string(
            processed, lang="eng", config="--oem 1 --psm 11"
        ).strip()

        spatial = extract_table_measurements(
            scaled_gray, crop_windows=((30, 40), (10, 50))
        )

        measurement_text = [
            f"{field.replace('_', ' ')}: {value}"
            for field, value in spatial.items()
        ]

        return "\n".join(measurement_text + [text])

    except ValueError:
        raise

    except Exception as error:
        raise ValueError(f"Image extraction failed: {str(error)}")
