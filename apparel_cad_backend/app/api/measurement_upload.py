from fastapi import APIRouter, UploadFile, File, HTTPException
from openpyxl import load_workbook
import io
import re

from app.services.document_classifier import classify_document_text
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
    sheets = extract_excel_sheets(contents)
    return "\n".join(
        f"Sheet: {sheet['name']}\n{sheet['text']}" for sheet in sheets
    )


def extract_excel_sheets(contents: bytes) -> list[dict[str, str]]:
    workbook = load_workbook(io.BytesIO(contents), data_only=True, read_only=True)
    sheets = []
    try:
        for sheet in workbook.worksheets:
            rows = []
            for row in sheet.iter_rows(values_only=True):
                values = [str(value).strip() for value in row if value is not None]
                if values:
                    rows.append(" | ".join(values))
            sheets.append({"name": sheet.title, "text": "\n".join(rows)})
    finally:
        workbook.close()
    return sheets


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
            sheets = extract_excel_sheets(contents)
            extracted_text = "\n".join(
                f"Sheet: {sheet['name']}\n{sheet['text']}" for sheet in sheets
            )
            file_type = "excel"
            unit_type = "sheet"
            units_processed = len(sheets)
            classification_units = [
                {
                    "unit_type": "worksheet",
                    "worksheet_name": sheet["name"],
                    "classifications": classify_document_text(sheet["text"]),
                }
                for sheet in sheets
            ]

        elif extension == ".pdf":
            pages = extract_pdf_pages(contents)
            extracted_text = "\n\n".join(pages)
            file_type = "pdf"
            unit_type = "page"
            units_processed = len(pages)
            classification_units = [
                {
                    "unit_type": "page",
                    "page_number": page_number,
                    "classifications": classify_document_text(
                        page.partition("\n")[2]
                    ),
                }
                for page_number, page in enumerate(pages, start=1)
            ]

        else:
            extracted_text = extract_image_text(contents)
            file_type = "image"
            unit_type = "image"
            units_processed = 1
            classification_units = [
                {
                    "unit_type": "image",
                    "filename": filename,
                    "classifications": classify_document_text(extracted_text),
                }
            ]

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
            "document_classification": {
                "method": "local_keyword_evidence",
                "confidence_note": (
                    "Heuristic evidence score, not a calibrated probability"
                ),
                "units": classification_units,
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
