from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from app.exporters.pattern_export import (
    render_pattern_dxf,
    render_pattern_svg,
)
from app.pattern_engine.tshirt import (
    PatternGeometryError,
    generate_tshirt_pattern_from_mapped,
)
from app.persistence.pattern_drafts import (
    PatternDraftConflictError,
    PatternDraftRepository,
)
from app.schemas.pattern import (
    MappedPatternMeasurement,
    PatternConstruction,
    PatternDimension,
    PatternGeometry,
)
from app.schemas.pattern_workflow import (
    GeneratedPatternResponse,
    PatternGenerationRequest,
    PatternMeasurementChange,
    PatternPieceChange,
    PatternTechnicalApprovalRequest,
    PatternVersionComparison,
    PatternValidationReport,
)
from app.schemas.techpack_measurement import MeasurementSource
from app.services.pattern_validation import validate_pattern_geometry


_MM_PER_UNIT = {
    "cm": 10.0,
    "in": 25.4,
}


def _approved_snapshot(draft: dict[str, Any]) -> dict[str, Any]:
    return {
        "pattern_id": draft["pattern_id"],
        "source_extraction_id": draft["source_extraction_id"],
        "garment_type": draft["garment_type"],
        "size": draft["size"],
        "approved_by": draft["approved_by"],
        "approved_at": (
            draft["approved_at"].isoformat()
            if draft["approved_at"] is not None
            else None
        ),
        "construction": draft["construction"],
        "measurements": jsonable_encoder(draft["measurements"]),
    }


def _mapped_measurements(
    draft: dict[str, Any],
) -> dict[PatternDimension, MappedPatternMeasurement]:
    mapped = {}
    for measurement in draft["measurements"]:
        dimension = measurement["dimension"]
        value = measurement["value"]
        unit = measurement["unit"]
        if (
            measurement["status"] != "verified"
            or value is None
            or unit not in _MM_PER_UNIT
            or measurement["origin"] is None
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Approved snapshot contains an incomplete "
                    f"{dimension!r} measurement"
                ),
            )
        mapped[dimension] = MappedPatternMeasurement(
            dimension=dimension,
            value_mm=value * _MM_PER_UNIT[unit],
            unit_used=unit,
            unit_source=measurement["unit_source"],
            origin=measurement["origin"],
            pom=measurement["pom"] or dimension,
            description=None,
            source_references=[
                MeasurementSource.model_validate(source)
                for source in measurement["source_references"]
            ],
            entered_by=measurement["entered_by"],
            reviewed_by=measurement["reviewed_by"],
            formula=measurement["formula"],
        )
    return mapped


def _generation_response(
    record: dict[str, Any],
) -> GeneratedPatternResponse:
    geometry = PatternGeometry.model_validate(record["geometry_json"])
    validation = record.get("validation")
    technical_approval = record.get("technical_approval")
    return GeneratedPatternResponse(
        generated_pattern_id=record["generated_pattern_id"],
        pattern_id=record["pattern_id"],
        version=record["version"],
        status="generated",
        drafting_profile=geometry.drafting_profile,
        geometry_valid=geometry.geometry_valid,
        production_ready=False,
        validation_issues=geometry.validation_issues,
        validation=(
            PatternValidationReport.model_validate(validation)
            if validation is not None
            else None
        ),
        technical_approval_status=(
            "approved" if technical_approval is not None else "not_approved"
        ),
        technical_approved_by=(
            technical_approval["approved_by"]
            if technical_approval is not None
            else None
        ),
        technical_approved_at=(
            technical_approval["approved_at"]
            if technical_approval is not None
            else None
        ),
        created_by=record["created_by"],
        created_at=record["created_at"],
    )


def generate_approved_pattern(
    repository: PatternDraftRepository,
    pattern_id: str,
    request: PatternGenerationRequest,
    actor_subject: str,
) -> GeneratedPatternResponse:
    draft = repository.get(pattern_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Pattern draft not found")
    if draft["status"] != "approved":
        raise HTTPException(
            status_code=409,
            detail="Pattern generation requires an approved measurement snapshot",
        )
    if draft["construction"] is None:
        raise HTTPException(
            status_code=409,
            detail="Approved pattern draft has no construction settings",
        )

    construction = PatternConstruction.model_validate(draft["construction"])
    try:
        geometry = generate_tshirt_pattern_from_mapped(
            size=draft["size"],
            construction=construction,
            mapped=_mapped_measurements(draft),
        )
    except PatternGeometryError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    if not geometry.geometry_valid:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Generated geometry failed validation",
                "issues": [
                    issue.model_dump(mode="json")
                    for issue in geometry.validation_issues
                    if issue.severity == "error"
                ],
            },
        )

    svg_content = render_pattern_svg(geometry)
    dxf_content = render_pattern_dxf(geometry)
    validation = validate_pattern_geometry(geometry, dxf_content)
    if validation.status == "failed":
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Generated pattern failed technical validation",
                "validation": validation.model_dump(mode="json"),
            },
        )

    now = datetime.now(timezone.utc)
    try:
        record = repository.create_generation(
            pattern_id,
            {
                "generated_pattern_id": f"GP-{uuid4().hex[:12].upper()}",
                "status": "generated",
                "drafting_profile": geometry.drafting_profile,
                "geometry_valid": geometry.geometry_valid,
                "production_ready": geometry.production_ready,
                "geometry_json": geometry.model_dump(mode="json"),
                "svg_content": svg_content,
                "dxf_content": dxf_content,
                "approved_snapshot": _approved_snapshot(draft),
                "created_by": actor_subject,
                "created_at": now,
            },
            validation={
                "validation_id": validation.validation_id,
                "status": validation.status,
                "report_json": validation.model_dump(
                    mode="json",
                    exclude={"validation_id"},
                ),
                "validated_at": validation.validated_at,
            },
        )
    except PatternDraftConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if record is None:
        raise HTTPException(status_code=404, detail="Pattern draft not found")
    return _generation_response(record)


def get_generated_pattern(
    repository: PatternDraftRepository,
    pattern_id: str,
    version: int | None = None,
) -> dict[str, Any]:
    record = repository.get_generation(pattern_id, version)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail="Generated pattern version not found",
        )
    return record


def list_generated_patterns(
    repository: PatternDraftRepository,
    pattern_id: str,
) -> list[GeneratedPatternResponse]:
    if repository.get(pattern_id) is None:
        raise HTTPException(status_code=404, detail="Pattern draft not found")
    return [
        _generation_response(record)
        for record in repository.list_generations(pattern_id)
    ]


def approve_generated_pattern(
    repository: PatternDraftRepository,
    pattern_id: str,
    version: int,
    request: PatternTechnicalApprovalRequest,
    actor_subject: str,
) -> GeneratedPatternResponse:
    record = repository.get_generation(pattern_id, version)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail="Generated pattern version not found",
        )
    validation_data = record.get("validation")
    if validation_data is None:
        raise HTTPException(
            status_code=409,
            detail="Technical approval requires a validation report",
        )
    validation = PatternValidationReport.model_validate(validation_data)
    if validation.status == "failed":
        raise HTTPException(
            status_code=409,
            detail="Pattern validation errors must be resolved before approval",
        )
    required_acknowledgements = {
        issue.code
        for issue in validation.issues
        if issue.severity == "warning"
    }
    provided_acknowledgements = set(request.acknowledged_warning_codes)
    if required_acknowledgements != provided_acknowledgements:
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "Acknowledge every validation warning, and no unknown "
                    "warning codes, before technical approval"
                ),
                "required_warning_codes": sorted(required_acknowledgements),
            },
        )
    try:
        approved = repository.approve_generation(
            record["generated_pattern_id"],
            actor_subject,
            datetime.now(timezone.utc),
            request.reason,
            sorted(provided_acknowledgements),
        )
    except PatternDraftConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if approved is None:
        raise HTTPException(
            status_code=404,
            detail="Generated pattern version not found",
        )
    return _generation_response(approved)


def compare_pattern_versions(
    repository: PatternDraftRepository,
    pattern_id: str,
    from_version: int,
    to_version: int,
) -> PatternVersionComparison:
    before = repository.get_generation(pattern_id, from_version)
    after = repository.get_generation(pattern_id, to_version)
    if before is None or after is None:
        raise HTTPException(
            status_code=404,
            detail="One or both generated pattern versions were not found",
        )

    before_geometry = PatternGeometry.model_validate(before["geometry_json"])
    after_geometry = PatternGeometry.model_validate(after["geometry_json"])
    before_measurements = {
        measurement.dimension: measurement
        for measurement in before_geometry.measurement_inputs
    }
    after_measurements = {
        measurement.dimension: measurement
        for measurement in after_geometry.measurement_inputs
    }
    measurement_changes = []
    for dimension in sorted(
        before_measurements.keys() | after_measurements.keys()
    ):
        old = before_measurements.get(dimension)
        new = after_measurements.get(dimension)
        if old is not None and new is not None:
            provenance_changed = (
                old.model_dump(exclude={"value_mm"})
                != new.model_dump(exclude={"value_mm"})
            )
            if old.value_mm == new.value_mm and not provenance_changed:
                continue
        else:
            provenance_changed = True
        measurement_changes.append(PatternMeasurementChange(
            dimension=dimension,
            before_mm=old.value_mm if old is not None else None,
            after_mm=new.value_mm if new is not None else None,
            delta_mm=(
                new.value_mm - old.value_mm
                if old is not None and new is not None
                else None
            ),
            provenance_changed=provenance_changed,
        ))

    piece_fields = (
        "label",
        "stitching_line",
        "cutting_outline",
        "seam_allowances_mm",
        "grainline",
        "fold_line",
        "notches",
        "drill_holes",
        "darts",
        "annotations",
    )
    before_pieces = {
        piece.label.piece_id: piece
        for piece in before_geometry.pieces
    }
    after_pieces = {
        piece.label.piece_id: piece
        for piece in after_geometry.pieces
    }
    piece_changes = []
    for piece_id in sorted(before_pieces.keys() | after_pieces.keys()):
        old_piece = before_pieces.get(piece_id)
        new_piece = after_pieces.get(piece_id)
        if old_piece is None:
            piece_changes.append(PatternPieceChange(
                piece_id=piece_id,
                change="added",
            ))
        elif new_piece is None:
            piece_changes.append(PatternPieceChange(
                piece_id=piece_id,
                change="removed",
            ))
        else:
            changed_components = [
                field
                for field in piece_fields
                if getattr(old_piece, field) != getattr(new_piece, field)
            ]
            if changed_components:
                piece_changes.append(PatternPieceChange(
                    piece_id=piece_id,
                    change="modified",
                    changed_components=changed_components,
                ))
    geometry_identical = (
        not piece_changes
        and before_geometry.size == after_geometry.size
        and before_geometry.drafting_profile == after_geometry.drafting_profile
    )
    return PatternVersionComparison(
        pattern_id=pattern_id,
        from_version=from_version,
        to_version=to_version,
        geometry_identical=geometry_identical,
        measurement_changes=measurement_changes,
        piece_changes=piece_changes,
    )
