from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.exporters.pattern_export import (
    render_pattern_dxf,
    render_pattern_svg,
)
from app.pattern_engine.tshirt import (
    PatternGeometryError,
    generate_tshirt_pattern,
)
from app.schemas.pattern import (
    PatternGeometry,
    TShirtPatternFromExtractionRequest,
    TShirtPatternRequest,
)
from app.services.measurement_mapping import (
    PatternMeasurementError,
    infer_pattern_measurement_mapping,
)


router = APIRouter(
    prefix="/api/patterns",
    tags=["Pattern Making"],
)


def _pattern_archive(pattern: PatternGeometry) -> StreamingResponse:
    archive = BytesIO()
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as files:
        files.writestr(
            "basic_tshirt_pattern.json",
            pattern.model_dump_json(indent=2),
        )
        files.writestr(
            "basic_tshirt_pattern.svg",
            render_pattern_svg(pattern),
        )
        files.writestr(
            "basic_tshirt_pattern.dxf",
            render_pattern_dxf(pattern),
        )
    archive.seek(0)
    return StreamingResponse(
        archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                'attachment; filename="basic_tshirt_pattern.zip"'
            )
        },
    )


@router.post(
    "/tshirt",
    response_class=StreamingResponse,
    summary="Generate a preliminary T-shirt pattern",
    description=(
        "Requires explicit POM mappings to verified, unit-aware measurements. "
        "Returns editable pattern JSON, SVG, and DXF files in a ZIP archive."
    ),
)
def generate_tshirt_pattern_files(request: TShirtPatternRequest):
    try:
        pattern = generate_tshirt_pattern(request)
    except (PatternMeasurementError, PatternGeometryError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    return _pattern_archive(pattern)


@router.post(
    "/tshirt/from-extraction",
    response_class=StreamingResponse,
    summary="Generate a T-shirt pattern from extracted tech-pack measurements",
    description=(
        "Pass the measurement_extraction object returned by "
        "/api/measurements/upload-sheet. Recognized labels are mapped "
        "automatically; optional exact POM overrides handle nonstandard "
        "labels. Only verified numeric values with extracted units or an "
        "explicit user-confirmed unit override are accepted."
    ),
)
def generate_tshirt_pattern_from_extraction(
    request: TShirtPatternFromExtractionRequest,
):
    try:
        mapping = infer_pattern_measurement_mapping(request)
        pattern = generate_tshirt_pattern(TShirtPatternRequest(
            size=request.size,
            measurement_extraction=request.measurement_extraction,
            measurement_mapping=mapping,
            measurement_unit_override=request.measurement_unit_override,
            construction=request.construction,
        ))
    except (PatternMeasurementError, PatternGeometryError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    return _pattern_archive(pattern)
