from fastapi import APIRouter, UploadFile, File, HTTPException
from openpyxl import load_workbook
import io
import re

from app.services.pdf_extractor import extract_pdf_pages
from app.services.image_extractor import extract_image_text

router = APIRouter(
    prefix="/api/measurements",
    tags=["Measurement Upload"]
)

ALLOWED_EXTENSIONS = {
    ".xlsx", ".xlsm", ".pdf", ".jpg", ".jpeg", ".png"
}

MAX_FILE_SIZE = 10 * 1024 * 1024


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
            escaped = re.escape(name)
            # label then value (same line or next line)
            m = re.search(
                rf"(?i)(?<![a-z]){escaped}(?:\s*[\|:=\-]\s*|\s*\n\s*|\s+)([0-9]+(?:\.[0-9]+)?)",
                text
            )
            if not m:
                # value then label (OCR column disorder)
                m = re.search(
                    rf"(?i)([0-9]+(?:\.[0-9]+)?)\s*\n\s*{escaped}",
                    text
                )
            if m:
                measurements[field] = float(m.group(1))
                break

    return measurements


def extract_excel(contents: bytes) -> str:
    workbook = load_workbook(io.BytesIO(contents), data_only=True, read_only=True)
    rows = []

    for sheet in workbook.worksheets:
        rows.append(f"Sheet: {sheet.title}")
        for row in sheet.iter_rows(values_only=True):
            values = [str(v).strip() for v in row if v is not None]
            if values:
                rows.append(" | ".join(values))

    workbook.close()
    return "\n".join(rows)


@router.post("/upload-sheet")
async def upload_measurement_sheet(file: UploadFile = File(...)):
    filename = file.filename or ""
    extension = ("." + filename.rsplit(".", 1)[-1].lower() if "." in filename else "")

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported file format")

    contents = await file.read()

    if not contents:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    if len(contents) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="File exceeds 10 MB limit")

    try:
        if extension in {".xlsx", ".xlsm"}:
            extracted_text = extract_excel(contents)
            file_type = "excel"
            unit_type = "sheet"
            units_processed = sum(
                line.startswith("Sheet: ")
                for line in extracted_text.splitlines()
            )

        elif extension == ".pdf":
            pages = extract_pdf_pages(contents)
            extracted_text = "\n\n".join(pages)
            file_type = "pdf"
            unit_type = "page"
            units_processed = len(pages)

        else:
            extracted_text = extract_image_text(contents)
            file_type = "image"
            unit_type = "image"
            units_processed = 1

        parsed = parse_measurements(extracted_text)

        return {
            "status": "success",
            "message": "Tech pack processed successfully",
            "filename": filename,
            "file_type": file_type,
            "pack_summary": {
                "unit_type": unit_type,
                "units_processed": units_processed,
            },
            "extracted_text": extracted_text,
            "parsed_measurements": parsed,
            "extraction_status": (
                "measurements_found" if parsed else "manual_review_required"
            )
        }

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(status_code=422, detail=f"File processing failed: {str(error)}")

    finally:
        await file.close()
