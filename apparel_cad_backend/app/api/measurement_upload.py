
from fastapi import APIRouter, UploadFile, File, HTTPException
from openpyxl import load_workbook
from PIL import Image
import fitz
import pytesseract
import cv2
import numpy as np
import io
import re

# Update this path if your Tesseract installation differs.
pytesseract.pytesseract.tesseract_cmd = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

router = APIRouter(
    prefix="/api/measurements",
    tags=["Measurement Upload"]
)

ALLOWED_EXTENSIONS = {
    ".xlsx", ".xlsm", ".pdf", ".jpg", ".jpeg", ".png"
}

MAX_FILE_SIZE = 10 * 1024 * 1024

FIELDS = [
    "neck", "chest", "waist", "hip", "shoulder",
    "sleeve_length", "bicep", "wrist", "shirt_length",
    "armhole_depth", "front_length", "back_length"
]


def normalize_label(label: str) -> str:
    label = label.lower().strip()
    label = re.sub(r"[^a-z0-9]+", "_", label)
    return label.strip("_")


def parse_measurements(text: str) -> dict:
    measurements = {}

    aliases = {
        "neck": ["neck"],
        "chest": ["chest", "chest width"],
        "waist": ["waist"],
        "hip": ["hip", "hips"],
        "shoulder": ["shoulder", "shoulder width"],
        "sleeve_length": ["sleeve length", "sleeve_length"],
        "bicep": ["bicep", "biceps"],
        "wrist": ["wrist"],
        "shirt_length": ["shirt length", "shirt_length"],
        "armhole_depth": ["armhole depth", "armhole_depth"],
        "front_length": ["front length", "front_length"],
        "back_length": ["back length", "back_length"]
    }

    for field, names in aliases.items():
        for name in names:
            # Matches: "label | value", "label: value", "label value"
            pattern = (
                rf"(?i)(?<![a-z]){re.escape(name)}"
                rf"(?:\s*[\|:=\-]\s*|\s+)([0-9]+(?:\.[0-9]+)?)"
            )

            match = re.search(pattern, text, re.IGNORECASE)

            if match:
                measurements[field] = float(match.group(1))
                break

    return measurements


def extract_excel(contents: bytes) -> str:
    workbook = load_workbook(
        io.BytesIO(contents),
        data_only=True,
        read_only=True
    )

    rows = []

    for sheet in workbook.worksheets:
        rows.append(f"Sheet: {sheet.title}")

        for row in sheet.iter_rows(values_only=True):
            values = [
                str(value).strip()
                for value in row
                if value is not None
            ]

            if values:
                rows.append(" | ".join(values))

    workbook.close()
    return "\n".join(rows)


def extract_pdf(contents: bytes) -> str:
    document = fitz.open(
        stream=contents,
        filetype="pdf"
    )

    pages = []

    for page in document:
        text = page.get_text("text").strip()

        if not text:
            pix = page.get_pixmap(dpi=200)
            image = Image.frombytes(
                "RGB",
                [pix.width, pix.height],
                pix.samples
            )
            text = pytesseract.image_to_string(image)

        pages.append(text)

    document.close()
    return "\n".join(pages)


def extract_image(contents: bytes) -> str:
    image_array = np.frombuffer(
        contents,
        np.uint8
    )

    image = cv2.imdecode(
        image_array,
        cv2.IMREAD_COLOR
    )

    if image is None:
        raise ValueError("Unable to read image")

    gray = cv2.cvtColor(
        image,
        cv2.COLOR_BGR2GRAY
    )

    processed = cv2.threshold(
        gray,
        0,
        255,
        cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )[1]

    return pytesseract.image_to_string(processed)


@router.post("/upload-sheet")
async def upload_measurement_sheet(
    file: UploadFile = File(...)
):
    filename = file.filename or ""

    extension = (
        "." + filename.rsplit(".", 1)[-1].lower()
        if "." in filename else ""
    )

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file format"
        )

    contents = await file.read()

    if not contents:
        raise HTTPException(
            status_code=400,
            detail="Uploaded file is empty"
        )

    if len(contents) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="File exceeds 10 MB limit"
        )

    try:
        if extension in {".xlsx", ".xlsm"}:
            extracted_text = extract_excel(contents)
            file_type = "excel"

        elif extension == ".pdf":
            extracted_text = extract_pdf(contents)
            file_type = "pdf"

        else:
            extracted_text = extract_image(contents)
            file_type = "image"

        parsed = parse_measurements(extracted_text)

        return {
            "status": "success",
            "message": "Measurement sheet processed successfully",
            "filename": filename,
            "file_type": file_type,
            "extracted_text": extracted_text,
            "parsed_measurements": parsed,
            "extraction_status": (
                "measurements_found" if parsed
                else "manual_review_required"
            )
        }

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=422,
            detail=f"File processing failed: {str(error)}"
        )

    finally:
        await file.close()
