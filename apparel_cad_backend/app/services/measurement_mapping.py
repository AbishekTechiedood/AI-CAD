import re

from app.schemas.pattern import (
    MappedPatternMeasurement,
    PartialPatternMeasurementMapping,
    PatternDimension,
    PatternMeasurementMapping,
    TShirtPatternFromExtractionRequest,
    TShirtPatternRequest,
)
from app.schemas.techpack_measurement import TechPackMeasurement


_MM_PER_UNIT = {
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
}
_PATTERN_DIMENSIONS: tuple[PatternDimension, ...] = (
    "half_chest",
    "body_length",
    "shoulder_width",
    "armhole_depth",
    "neck_width",
    "front_neck_depth",
    "back_neck_depth",
    "sleeve_length",
    "bicep_half_width",
    "sleeve_opening_half_width",
)
_DIMENSION_LABELS: dict[PatternDimension, tuple[str, ...]] = {
    "half_chest": (
        "half chest",
        "1 2 chest",
        "chest half width",
        "half chest width",
    ),
    "body_length": ("body length", "shirt length", "total length"),
    "shoulder_width": ("shoulder width", "across shoulder"),
    "armhole_depth": ("armhole depth", "armpit height"),
    "neck_width": ("neck width", "neck opening width"),
    "front_neck_depth": ("front neck depth", "front neck drop"),
    "back_neck_depth": ("back neck depth", "back neck drop"),
    "sleeve_length": ("sleeve length",),
    "bicep_half_width": (
        "half bicep",
        "bicep half width",
        "half bicep width",
        "1/2 biceps 0,5 cm below armpit line",
    ),
    "sleeve_opening_half_width": (
        "half sleeve opening",
        "half sleeve opening width",
        "sleeve opening half width",
        "1/2 sleeve opening",
    ),
}


class PatternMeasurementError(ValueError):
    pass


def _normalize_reference(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _matches_reference(
    measurement: TechPackMeasurement,
    reference: str,
) -> bool:
    normalized_reference = _normalize_reference(reference)
    if _normalize_reference(measurement.pom or "") == normalized_reference:
        return True
    return any(
        _normalize_reference(observation.description or "")
        == normalized_reference
        for observation in measurement.observations
    )


def _map_dimension(
    request: TShirtPatternRequest,
    dimension: PatternDimension,
) -> MappedPatternMeasurement:
    reference = getattr(request.measurement_mapping, dimension)
    matches = [
        measurement
        for measurement in request.measurement_extraction.measurements
        if _matches_reference(measurement, reference)
    ]
    if not matches:
        raise PatternMeasurementError(
            f"No extracted measurement matches mapping for {dimension!r}: "
            f"{reference!r}"
        )
    if len(matches) > 1:
        raise PatternMeasurementError(
            f"Measurement mapping for {dimension!r} is ambiguous: "
            f"{reference!r}"
        )

    measurement = matches[0]
    if measurement.validation_status != "verified" or measurement.flags:
        raise PatternMeasurementError(
            f"Measurement {reference!r} for {dimension!r} is not validated; "
            f"status={measurement.validation_status!r}, "
            f"flags={measurement.flags}"
        )

    values = [
        (observation, value)
        for observation in measurement.observations
        for value in observation.size_values
        if value.size is not None
        and value.size.casefold() == request.size.casefold()
    ]
    if len(values) != 1:
        raise PatternMeasurementError(
            f"Expected exactly one {request.size!r} value for {reference!r}; "
            f"found {len(values)}"
        )

    observation, value = values[0]
    unit = value.unit or request.measurement_unit_override
    if (
        value.validation_status != "verified"
        or value.value is None
        or unit is None
        or value.needs_review
        or value.flags
    ):
        raise PatternMeasurementError(
            f"Measurement value {reference!r} for size {request.size!r} "
            "must be numeric, unit-aware, and verified"
        )

    source_references = observation.source_references or [observation.source]
    return MappedPatternMeasurement(
        dimension=dimension,
        value_mm=value.value * _MM_PER_UNIT[unit],
        unit_used=unit,
        unit_source=(
            "tech_pack"
            if value.unit is not None
            else "user_confirmed_override"
        ),
        pom=measurement.pom or reference,
        description=observation.description,
        source_references=source_references,
    )


def map_validated_measurements(
    request: TShirtPatternRequest,
) -> dict[PatternDimension, MappedPatternMeasurement]:
    """Resolve explicit POM/description mappings from verified measurements."""
    return {
        dimension: _map_dimension(request, dimension)
        for dimension in _PATTERN_DIMENSIONS
    }


def infer_pattern_measurement_mapping(
    request: TShirtPatternFromExtractionRequest,
) -> PatternMeasurementMapping:
    """Map only exact, recognized labels; leave all values to validation."""
    overrides: PartialPatternMeasurementMapping = request.measurement_mapping
    references: dict[str, str] = {}

    for dimension in _PATTERN_DIMENSIONS:
        override = getattr(overrides, dimension)
        if override is not None:
            references[dimension] = override
            continue

        aliases = {
            _normalize_reference(alias)
            for alias in _DIMENSION_LABELS[dimension]
        }
        matches = []
        matched_label = None
        for measurement in request.measurement_extraction.measurements:
            labels = [
                measurement.pom or "",
                *(
                    observation.description or ""
                    for observation in measurement.observations
                ),
            ]
            exact_labels = [
                label for label in labels
                if _normalize_reference(label) in aliases
            ]
            if exact_labels:
                matches.append(measurement)
                matched_label = matched_label or exact_labels[0]

        if not matches:
            raise PatternMeasurementError(
                f"Could not identify {dimension!r} from extracted POM labels. "
                f"Set measurement_mapping.{dimension} to its exact POM code "
                "or description."
            )
        if len(matches) > 1:
            raise PatternMeasurementError(
                f"Multiple extracted measurements match {dimension!r}. "
                f"Set measurement_mapping.{dimension} to the exact POM code "
                "or description."
            )

        measurement = matches[0]
        references[dimension] = measurement.pom or matched_label or ""

    return PatternMeasurementMapping(**references)


def construction_value_mm(value: float, unit: str) -> float:
    return value * _MM_PER_UNIT[unit]
