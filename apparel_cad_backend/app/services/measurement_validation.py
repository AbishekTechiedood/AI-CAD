import re
from statistics import median

from app.schemas.techpack_measurement import (
    MeasurementExtractionIssue,
    MeasurementObservation,
    MeasurementSource,
    MeasurementValidation,
    MeasurementValidationIssue,
    SizeMeasurement,
    TechPackMeasurementExtraction,
)


_DESCRIPTION_TERMS = {
    "arm",
    "armhole",
    "armpit",
    "back",
    "bicep",
    "bottom",
    "chest",
    "circumference",
    "cuff",
    "collar",
    "decline",
    "depth",
    "drop",
    "fastening",
    "front",
    "hem",
    "height",
    "hip",
    "inseam",
    "length",
    "neck",
    "opening",
    "outseam",
    "shoulder",
    "sleeve",
    "stretched",
    "waist",
    "width",
}

_ISSUE_ACTIONS = {
    "missing_value": "verify_against_original_page",
    "unreadable_value": "verify_against_original_page",
    "duplicate_pom": "inspect_duplicate_measurement_rows",
    "conflicting_values": "compare_source_observations",
    "duplicate_ocr_observation": "review_merged_ocr_observations",
    "possible_ocr_artifact": "verify_against_original_page",
    "possible_anomalous_value": "manual_verification",
}


def _normalize_text(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _source_key(source: MeasurementSource) -> tuple[object, ...]:
    return (
        source.unit_type,
        source.page_number,
        source.worksheet_name,
        source.filename,
        source.table_index,
        source.row_number,
    )


def _source_references(
    observation: MeasurementObservation,
) -> list[MeasurementSource]:
    candidates = observation.source_references or [observation.source]
    unique = {}
    for source in candidates:
        unique.setdefault(_source_key(source), source)
    return list(unique.values())


def _same_document_unit(
    left: MeasurementSource,
    right: MeasurementSource,
) -> bool:
    if left.unit_type != right.unit_type:
        return False
    if left.unit_type == "page":
        return left.page_number == right.page_number
    if left.unit_type == "worksheet":
        return left.worksheet_name == right.worksheet_name
    return left.filename == right.filename


def _observation_signature(
    observation: MeasurementObservation,
) -> tuple[object, ...]:
    values = tuple(
        (
            (value.size or "").upper(),
            value.value,
            value.unit,
            (
                _normalize_text(value.raw_value)
                if value.value is None
                else None
            ),
            value.needs_review,
        )
        for value in observation.size_values
    )
    tolerance = (
        _normalize_text(observation.tolerance.raw)
        if observation.tolerance
        else None
    )
    return (
        _normalize_text(observation.description),
        values,
        tolerance,
        _normalize_text(observation.measurement_method),
    )


def _merge_exact_ocr_observations(
    observations: list[MeasurementObservation],
) -> tuple[list[MeasurementObservation], bool]:
    merged: list[MeasurementObservation] = []
    did_merge = False

    for observation in observations:
        references = _source_references(observation)
        observation.source_references = references
        duplicate = next(
            (
                existing
                for existing in merged
                if _observation_signature(existing)
                == _observation_signature(observation)
                and any(
                    _same_document_unit(left, right)
                    for left in _source_references(existing)
                    for right in references
                )
                and _source_key(existing.source) != _source_key(observation.source)
            ),
            None,
        )
        if duplicate is None:
            merged.append(observation)
            continue

        duplicate.source_references = list({
            _source_key(source): source
            for source in _source_references(duplicate) + references
        }.values())
        did_merge = True

    return merged, did_merge


def _description_is_plausible(description: str | None) -> bool:
    words = set(_normalize_text(description).split())
    return bool(words & _DESCRIPTION_TERMS)


def _anomalous_positions(
    observation: MeasurementObservation,
) -> set[int]:
    values = observation.size_values
    numeric = [
        (index, value.value)
        for index, value in enumerate(values)
        if value.value is not None
    ]
    differences = [
        right_value - left_value
        for (left_index, left_value), (right_index, right_value)
        in zip(numeric, numeric[1:])
        if right_index == left_index + 1
    ]
    if len(differences) < 3:
        return set()

    typical_differences = sorted(differences, key=abs)[
        : (len(differences) + 1) // 2
    ]
    typical_step = median(typical_differences)
    deviation = median(
        abs(step - typical_step) for step in typical_differences
    )
    threshold = max(
        4 * median(abs(step) for step in typical_differences),
        4 * deviation,
        0.5,
    )
    anomalies = set()

    for index in range(1, len(values) - 1):
        previous = values[index - 1].value
        current = values[index].value
        following = values[index + 1].value
        if previous is None or current is None or following is None:
            continue
        expected_from_previous = previous + typical_step
        expected_from_following = following - typical_step
        if (
            abs(current - expected_from_previous) > threshold
            and abs(current - expected_from_following) > threshold
        ):
            anomalies.add(index)

    return anomalies


def _display_value(value: SizeMeasurement) -> str | None:
    if value.raw_value:
        return value.raw_value
    return format(value.value, ".15g") if value.value is not None else None


def _validation_issue(
    *,
    pom: str | None,
    issue: str,
    sources: list[MeasurementSource],
    size: str | None = None,
    observed_value: str | None = None,
) -> MeasurementValidationIssue:
    pages = list(dict.fromkeys(
        source.page_number
        for source in sources
        if source.page_number is not None
    ))
    return MeasurementValidationIssue(
        pom=pom,
        issue=issue,
        source_page=pages[0] if pages else None,
        source_pages=pages,
        size=size,
        observed_value=observed_value,
        action=_ISSUE_ACTIONS[issue],
        sources=sources,
    )


def _deduplicate_issues(
    issues: list[MeasurementValidationIssue],
) -> list[MeasurementValidationIssue]:
    unique = {}
    for issue in issues:
        key = (
            issue.pom,
            issue.issue,
            issue.size,
            issue.observed_value,
            tuple(_source_key(source) for source in issue.sources),
        )
        unique.setdefault(key, issue)
    return list(unique.values())


def validate_measurement_extraction(
    extraction: TechPackMeasurementExtraction,
) -> tuple[TechPackMeasurementExtraction, MeasurementValidation]:
    """Validate extracted values without changing or inferring measurements."""
    validated = extraction.model_copy(deep=True)
    validation_issues: list[MeasurementValidationIssue] = []

    for measurement in validated.measurements:
        measurement.flags = []
        measurement.observations, merged_ocr = _merge_exact_ocr_observations(
            measurement.observations
        )
        if merged_ocr:
            measurement.flags.append("duplicate_ocr_observation")
            sources = [
                source
                for observation in measurement.observations
                for source in _source_references(observation)
            ]
            validation_issues.append(_validation_issue(
                pom=measurement.pom,
                issue="duplicate_ocr_observation",
                sources=list({
                    _source_key(source): source for source in sources
                }.values()),
            ))

        plausible_observations = [
            observation
            for observation in measurement.observations
            if _description_is_plausible(observation.description)
        ]
        artifact_observations = set()
        if len(measurement.observations) > 1 and plausible_observations:
            for observation in measurement.observations:
                unreadable_count = sum(
                    value.needs_review for value in observation.size_values
                )
                if (
                    not _description_is_plausible(observation.description)
                    or (
                        observation.size_values
                        and unreadable_count * 2 >= len(observation.size_values)
                    )
                ):
                    artifact_observations.add(id(observation))
                    measurement.flags.append("possible_ocr_artifact")
                    validation_issues.append(_validation_issue(
                        pom=measurement.pom,
                        issue="possible_ocr_artifact",
                        sources=_source_references(observation),
                    ))

        anomaly_positions = {}
        for observation in measurement.observations:
            anomaly_positions[id(observation)] = _anomalous_positions(
                observation
            )
            for index in anomaly_positions[id(observation)]:
                value = observation.size_values[index]
                value.flags = ["possible_anomalous_value"]
                value.validation_status = "review_required"
                measurement.flags.append("possible_anomalous_value")
                validation_issues.append(_validation_issue(
                    pom=measurement.pom,
                    issue="possible_anomalous_value",
                    sources=_source_references(observation),
                    size=value.size,
                    observed_value=_display_value(value),
                ))

        if len(measurement.observations) > 1:
            measurement.flags.append("duplicate_pom")
            validation_issues.append(_validation_issue(
                pom=measurement.pom,
                issue="duplicate_pom",
                sources=list({
                    _source_key(source): source
                    for observation in measurement.observations
                    for source in _source_references(observation)
                }.values()),
            ))

        values_by_position: dict[
            tuple[str | None, str | None],
            list[tuple[MeasurementObservation, int, SizeMeasurement]],
        ] = {}
        for observation in measurement.observations:
            for index, value in enumerate(observation.size_values):
                if value.value is None:
                    continue
                key = (
                    value.size.upper() if value.size is not None else None,
                    value.unit,
                )
                values_by_position.setdefault(key, []).append(
                    (observation, index, value)
                )

        for (size, _), entries in values_by_position.items():
            if len({value.value for _, _, value in entries}) < 2:
                continue
            artifact_entries = [
                (observation, value)
                for observation, index, value in entries
                if id(observation) in artifact_observations
                or index in anomaly_positions[id(observation)]
            ]
            if artifact_entries:
                for observation, value in artifact_entries:
                    if "possible_ocr_artifact" not in value.flags:
                        value.flags.append("possible_ocr_artifact")
                    measurement.flags.append("possible_ocr_artifact")
                    validation_issues.append(_validation_issue(
                        pom=measurement.pom,
                        issue="possible_ocr_artifact",
                        sources=_source_references(observation),
                        size=value.size,
                        observed_value=_display_value(value),
                    ))
                continue

            measurement.flags.append("conflicting_values")
            for observation, _, value in entries:
                validation_issues.append(_validation_issue(
                    pom=measurement.pom,
                    issue="conflicting_values",
                    sources=_source_references(observation),
                    size=value.size or size,
                    observed_value=_display_value(value),
                ))

        for observation in measurement.observations:
            for value in observation.size_values:
                if value.value is not None:
                    continue
                if value.needs_review:
                    value.flags = ["unreadable_value"]
                    value.validation_status = "unreadable"
                    issue = "unreadable_value"
                else:
                    value.flags = ["missing_value"]
                    value.validation_status = "review_required"
                    issue = "missing_value"
                measurement.flags.append(issue)
                validation_issues.append(_validation_issue(
                    pom=measurement.pom,
                    issue=issue,
                    sources=_source_references(observation),
                    size=value.size,
                    observed_value=_display_value(value),
                ))

        measurement.flags = list(dict.fromkeys(measurement.flags))
        all_values = [
            value
            for observation in measurement.observations
            for value in observation.size_values
        ]
        numeric_count = sum(value.value is not None for value in all_values)
        unreadable_count = sum(value.needs_review for value in all_values)

        for value in all_values:
            if value.value is not None and not value.flags:
                value.validation_status = (
                    "review_required"
                    if measurement.flags
                    else "verified"
                )
                value.confidence = 0.95 if not measurement.flags else 0.7
            elif value.value is not None:
                value.validation_status = "review_required"
                value.confidence = 0.7
            value.confidence = round(value.confidence, 2)

        if (
            all_values
            and numeric_count == 0
            and unreadable_count > 0
        ):
            measurement.validation_status = "unreadable"
            measurement.confidence = 0.0
        elif not measurement.flags and all_values and numeric_count == len(all_values):
            measurement.validation_status = "verified"
            measurement.confidence = 0.95
        else:
            measurement.validation_status = "review_required"
            measurement.confidence = round(
                0.5 + 0.4 * numeric_count / len(all_values), 2
            ) if all_values else 0.0

    validation_issues = _deduplicate_issues(validation_issues)
    validated.issues = [
        MeasurementExtractionIssue(
            code=issue.issue,
            pom=issue.pom,
            message=issue.issue.replace("_", " "),
            sources=issue.sources,
        )
        for issue in validation_issues
    ]

    total_records = len(validated.measurements)
    validated_records = sum(
        item.validation_status == "verified"
        for item in validated.measurements
    )
    unreadable_records = sum(
        item.validation_status == "unreadable"
        for item in validated.measurements
    )
    review_required = sum(
        item.validation_status == "review_required"
        for item in validated.measurements
    )
    if total_records == 0:
        status = "manual_review_required"
    elif unreadable_records == total_records:
        status = "unreadable"
    elif validated_records == total_records:
        status = "verified"
    else:
        status = "manual_review_required"

    summary = MeasurementValidation(
        status=status,
        total_records=total_records,
        validated_records=validated_records,
        review_required=review_required,
        unreadable_records=unreadable_records,
        confidence_method="heuristic_evidence_and_consistency_checks",
        confidence_note=(
            "Confidence is a heuristic review aid, not a calibrated probability. "
            "Anomalies are flagged without correcting values."
        ),
        issues=validation_issues,
    )
    return validated, summary
