from fastapi import APIRouter, UploadFile, File, HTTPException
from openpyxl import load_workbook
import io
import re
from typing import Any

from app.services.document_classifier import classify_document_text
from app.services.measurement_extractor import extract_techpack_measurements
from app.services.measurement_validation import validate_measurement_extraction
from app.services.pdf_extractor import extract_pdf_pages
from app.services.image_extractor import extract_image_text
from app.schemas.techpack_measurement import TechPackMeasurementExtraction

router = APIRouter(
    prefix="/api/measurements",
    tags=["Measurement Upload"]
)

ALLOWED_EXTENSIONS = {
    ".xlsx", ".xlsm", ".pdf", ".jpg", ".jpeg", ".png"
}

MAX_FILE_SIZE = 10 * 1024 * 1024

_MEASUREMENT_ALIASES = {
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
    "back_length": ["back length", "back_length"],
}


def parse_measurements(text: str) -> dict:
    measurements = {}

    for field, names in _MEASUREMENT_ALIASES.items():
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


def _legacy_measurements(
    extraction: TechPackMeasurementExtraction,
) -> dict[str, float]:
    parsed = {}
    ambiguous_fields = set()

    for measurement in extraction.measurements:
        labels = [measurement.pom or ""]
        labels.extend(
            observation.description or ""
            for observation in measurement.observations
        )
        field = next(
            (
                field
                for field, names in _MEASUREMENT_ALIASES.items()
                if any(
                    re.search(
                        rf"(?<![a-z0-9]){re.escape(normalized_name)}(?![a-z0-9])",
                        re.sub(r"[^a-z0-9]+", " ", label.lower()),
                    )
                    for label in labels
                    for normalized_name in (
                        re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
                        for name in names
                    )
                )
            ),
            None,
        )
        if field is None:
            continue

        values = [
            value
            for observation in measurement.observations
            for value in observation.size_values
        ]
        if (
            measurement.flags
            or len(values) != 1
            or values[0].size is not None
            or values[0].value is None
        ):
            ambiguous_fields.add(field)
            parsed.pop(field, None)
        elif field in parsed:
            ambiguous_fields.add(field)
            parsed.pop(field, None)
        else:
            parsed[field] = values[0].value

    return {
        field: value
        for field, value in parsed.items()
        if field not in ambiguous_fields
    }


def extract_excel(contents: bytes) -> str:
    sheets = extract_excel_sheets(contents)
    return "\n".join(
        f"Sheet: {sheet['name']}\n{sheet['text']}" for sheet in sheets
    )


def extract_excel_sheets(contents: bytes) -> list[dict[str, Any]]:
    workbook = load_workbook(io.BytesIO(contents), data_only=True, read_only=True)
    sheets = []
    try:
        for sheet in workbook.worksheets:
            rows = []
            table_rows = []
            for row_number, row in enumerate(
                sheet.iter_rows(values_only=True),
                start=1,
            ):
                cells = ["" if value is None else str(value).strip() for value in row]
                while cells and not cells[-1]:
                    cells.pop()
                if not any(cells):
                    continue
                table_rows.append({"row_number": row_number, "cells": cells})
                values = [value for value in cells if value]
                if values:
                    rows.append(" | ".join(values))
            sheets.append({
                "name": sheet.title,
                "text": "\n".join(rows),
                "table_rows": table_rows,
            })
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
                    "extracted_text": sheet["text"],
                    "table_rows": sheet["table_rows"],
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
            classification_units = []
            for page_number, page in enumerate(pages, start=1):
                page_text = page.partition("\n")[2]
                classification_units.append({
                    "unit_type": "page",
                    "page_number": page_number,
                    "extracted_text": page_text,
                    "classifications": classify_document_text(page_text),
                })

        else:
            extracted_text = extract_image_text(contents)
            file_type = "image"
            unit_type = "image"
            units_processed = 1
            classification_units = [
                {
                    "unit_type": "image",
                    "filename": filename,
                    "extracted_text": extracted_text,
                    "classifications": classify_document_text(extracted_text),
                }
            ]

        measurement_extraction = extract_techpack_measurements(
            classification_units
        )
        measurement_extraction, measurement_validation = (
            validate_measurement_extraction(measurement_extraction)
        )
        parsed = _legacy_measurements(measurement_extraction)
        has_numeric_measurements = any(
            value.value is not None
            for measurement in measurement_extraction.measurements
            for observation in measurement.observations
            for value in observation.size_values
        )
        extraction_status = (
            "measurements_found"
            if has_numeric_measurements
            and measurement_validation.status == "verified"
            else "manual_review_required"
        )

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
            "measurement_extraction": measurement_extraction.model_dump(
                mode="json"
            ),
            "measurement_validation": measurement_validation.model_dump(
                mode="json"
            ),
            "extracted_text": extracted_text,
            "parsed_measurements": parsed,
            "extraction_status": extraction_status
        }

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(status_code=422, detail=f"File processing failed: {str(error)}")

    finally:
        await file.close()
