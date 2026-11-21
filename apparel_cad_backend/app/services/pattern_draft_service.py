from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

from app.persistence.pattern_drafts import (
    PatternDraftConflictError,
    PatternDraftIncompleteError,
    PatternDraftRepository,
)
from app.schemas.pattern import PatternDimension
from app.schemas.pattern_workflow import (
    PatternDraftApprovalRequest,
    PatternDraftPreparationRequest,
    PatternDraftResponse,
    PatternMeasurementCandidate,
    PatternMeasurementUpdateRequest,
)
from app.schemas.techpack_measurement import (
    MeasurementObservation,
    MeasurementSource,
    TechPackMeasurement,
    TechPackMeasurementExtraction,
)
from app.services.measurement_mapping import (
    _DIMENSION_LABELS,
    _normalize_reference,
)


_PATTERN_DIMENSIONS: tuple[PatternDimension, ...] = tuple(
    _DIMENSION_LABELS
)


def _candidate_sources(
    observation: MeasurementObservation,
) -> list[MeasurementSource]:
    sources = observation.source_references or [observation.source]
    unique = {}
    for source in sources:
        key = source.model_dump_json()
        unique.setdefault(key, source)
    return list(unique.values())


def _matches_measurement(
    measurement: TechPackMeasurement,
    dimension: PatternDimension,
    override: str | None,
) -> bool:
    labels = [
        measurement.pom or "",
        *(
            observation.description or ""
            for observation in measurement.observations
        ),
    ]
    normalized = {_normalize_reference(label) for label in labels}
    if override is not None:
        return _normalize_reference(override) in normalized
    aliases = {
        _normalize_reference(alias)
        for alias in _DIMENSION_LABELS[dimension]
    }
    return bool(normalized & aliases)


def _candidate_records(
    measurement: TechPackMeasurement,
    size: str,
) -> list[PatternMeasurementCandidate]:
    candidates = []
    for observation in measurement.observations:
        for value in observation.size_values:
            if value.size is None or value.size.casefold() != size.casefold():
                continue
            candidates.append(PatternMeasurementCandidate(
                pom=measurement.pom,
                description=observation.description,
                value=value.value,
                unit=value.unit,
                raw_value=value.raw_value,
                needs_review=value.needs_review,
                flags=value.flags,
                measurement_flags=measurement.flags,
                validation_status=value.validation_status,
                source_references=_candidate_sources(observation),
            ))
    return candidates


def _initial_measurement(
    *,
    pattern_id: str,
    dimension: PatternDimension,
    size: str,
    extraction: TechPackMeasurementExtraction,
    override: str | None,
    unit_override: str | None,
) -> dict[str, Any]:
    matches = [
        measurement
        for measurement in extraction.measurements
        if _matches_measurement(measurement, dimension, override)
    ]
    candidates = [
        candidate
        for measurement in matches
        for candidate in _candidate_records(measurement, size)
    ]
    selected = None
    if len(matches) == 1 and candidates:
        clean_candidates = [
            candidate
            for candidate in candidates
            if candidate.value is not None
            and not candidate.flags
            and not candidate.needs_review
        ]
        clean_values = {
            (
                candidate.value,
                candidate.unit or unit_override,
            )
            for candidate in clean_candidates
        }
        if len(clean_values) == 1:
            selected = clean_candidates[0]
        elif clean_values:
            selected = None

    measurement = matches[0] if len(matches) == 1 else None
    source_references = list({
        source.model_dump_json(): source
        for candidate in candidates
        for source in candidate.source_references
    }.values())
    pom = (
        measurement.pom
        if measurement is not None
        else (candidates[0].pom if candidates else None)
    )

    if measurement is None and not candidates:
        status = "missing"
    elif not candidates or all(
        candidate.value is None
        for candidate in candidates
    ):
        status = (
            "unreadable"
            if candidates and any(
                candidate.validation_status == "unreadable"
                for candidate in candidates
            )
            else "missing"
        )
    elif (
        selected is not None
        and measurement is not None
        and measurement.validation_status == "verified"
        and not measurement.flags
        and (selected.unit is not None or unit_override is not None)
    ):
        status = "verified"
    else:
        status = "review_required"

    selected_unit = (
        selected.unit or unit_override
        if selected is not None
        else None
    )
    return {
        "measurement_id": str(uuid4()),
        "pattern_id": pattern_id,
        "dimension": dimension,
        "pom": pom,
        "value": selected.value if selected is not None else None,
        "unit": selected_unit,
        "unit_source": (
            "tech_pack"
            if selected is not None and selected.unit is not None
            else (
                "user_confirmed_override"
                if selected is not None and unit_override is not None
                else None
            )
        ),
        "origin": "ocr" if candidates else None,
        "status": status,
        "source_references": [
            source.model_dump(mode="json")
            for source in source_references
        ],
        "candidates": [
            candidate.model_dump(mode="json")
            for candidate in candidates
        ],
        "source_note": None,
        "formula": None,
        "entered_by": None,
        "entered_at": None,
        "reviewed_by": None,
        "reviewed_at": None,
        "review_reason": None,
        "history": [],
    }


def _draft_status(measurements: list[dict[str, Any]]) -> str:
    statuses = {measurement["status"] for measurement in measurements}
    if "missing" in statuses or "unreadable" in statuses:
        return "measurements_incomplete"
    if "review_required" in statuses:
        return "review_required"
    return "ready_for_approval"


def _as_response(draft: dict[str, Any]) -> PatternDraftResponse:
    return PatternDraftResponse(
        pattern_id=draft["pattern_id"],
        source_extraction_id=draft["source_extraction_id"],
        garment_type=draft["garment_type"],
        size=draft["size"],
        status=draft["status"],
        measurement_unit_override=draft["measurement_unit_override"],
        created_by=draft["created_by"],
        created_at=draft["created_at"],
        updated_at=draft["updated_at"],
        approved_by=draft["approved_by"],
        approved_at=draft["approved_at"],
        construction=draft["construction"],
        measurements=draft["measurements"],
    )


def prepare_pattern_draft(
    repository: PatternDraftRepository,
    request: PatternDraftPreparationRequest,
    actor_subject: str,
) -> PatternDraftResponse:
    pattern_id = f"PT-{uuid4().hex[:12].upper()}"
    source_extraction_id = f"EX-{uuid4().hex[:12].upper()}"
    now = datetime.now(timezone.utc)
    measurements = [
        _initial_measurement(
            pattern_id=pattern_id,
            dimension=dimension,
            size=request.size,
            extraction=request.measurement_extraction,
            override=getattr(request.measurement_mapping, dimension),
            unit_override=request.measurement_unit_override,
        )
        for dimension in _PATTERN_DIMENSIONS
    ]
    snapshot = request.measurement_extraction.model_dump(mode="json")
    draft = {
        "pattern_id": pattern_id,
        "source_extraction_id": source_extraction_id,
        "garment_type": request.garment_type,
        "size": request.size,
        "status": _draft_status(measurements),
        "measurement_unit_override": request.measurement_unit_override,
        "extraction_snapshot": snapshot,
        "construction": None,
        "created_by": actor_subject,
        "created_at": now,
        "updated_at": now,
        "approved_by": None,
        "approved_at": None,
    }
    created = repository.create(draft, measurements)
    return _as_response(created)


def get_pattern_draft(
    repository: PatternDraftRepository,
    pattern_id: str,
) -> PatternDraftResponse:
    draft = repository.get(pattern_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Pattern draft not found")
    return _as_response(draft)


def update_pattern_measurements(
    repository: PatternDraftRepository,
    pattern_id: str,
    request: PatternMeasurementUpdateRequest,
    actor_subject: str,
) -> PatternDraftResponse:
    draft = repository.get(pattern_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Pattern draft not found")
    if draft["status"] == "approved":
        raise HTTPException(
            status_code=409,
            detail="Approved pattern measurements are immutable",
        )

    measurements = {
        item["dimension"]: item for item in draft["measurements"]
    }
    now = datetime.now(timezone.utc)
    for update in request.updates:
        measurement = measurements[update.dimension]
        if update.action == "confirm":
            if measurement["value"] is None or measurement["unit"] is None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"{update.dimension} has no complete value to confirm"
                    ),
                )
            measurement["status"] = "verified"
            measurement["reviewed_by"] = actor_subject
            measurement["reviewed_at"] = now
            measurement["review_reason"] = update.reason
        else:
            if update.action == "enter" and measurement["status"] != "missing":
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"{update.dimension} already has a value; use replace"
                    ),
                )
            if update.action == "replace" and measurement["value"] is None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"{update.dimension} has no value; use enter"
                    ),
                )
            measurement["value"] = update.value
            measurement["unit"] = update.unit
            measurement["unit_source"] = "manual_entry"
            measurement["origin"] = "manual"
            measurement["status"] = "review_required"
            measurement["entered_by"] = actor_subject
            measurement["entered_at"] = now
            measurement["source_note"] = update.source_note
            measurement["reviewed_by"] = None
            measurement["reviewed_at"] = None
            measurement["review_reason"] = None

        history = measurement["history"]
        history.append({
            "action": update.action,
            "actor": actor_subject,
            "reason": update.reason,
            "value": measurement["value"],
            "unit": measurement["unit"],
            "at": now.isoformat(),
        })

    updated_measurements = list(measurements.values())
    try:
        updated = repository.save(
            pattern_id,
            [
                {
                    **measurement,
                    "pattern_id": pattern_id,
                }
                for measurement in updated_measurements
            ],
            {
                "status": _draft_status(updated_measurements),
                "updated_at": now,
            },
            expected_updated_at=draft["updated_at"],
        )
    except PatternDraftConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if updated is None:
        raise HTTPException(status_code=404, detail="Pattern draft not found")
    return _as_response(updated)


def approve_pattern_draft(
    repository: PatternDraftRepository,
    pattern_id: str,
    request: PatternDraftApprovalRequest,
    actor_subject: str,
) -> PatternDraftResponse:
    draft = repository.get(pattern_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Pattern draft not found")
    if draft["status"] == "approved":
        raise HTTPException(
            status_code=409,
            detail="Pattern draft is already approved",
        )

    now = datetime.now(timezone.utc)
    try:
        updated = repository.approve(
            pattern_id,
            request.construction.model_dump(mode="json"),
            actor_subject,
            now,
            expected_updated_at=draft["updated_at"],
        )
    except PatternDraftIncompleteError as error:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "All required measurements must be reviewed first",
                "measurements": error.dimensions,
            },
        ) from error
    except PatternDraftConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if updated is None:
        raise HTTPException(status_code=404, detail="Pattern draft not found")
    return _as_response(updated)
