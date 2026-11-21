from contextlib import ExitStack
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

from app.persistence.pattern_drafts import PatternDraftRepository
from app.schemas.pattern_workflow import (
    PatternDraftApprovalRequest,
    PatternDraftPreparationRequest,
    PatternGenerationRequest,
    PatternMeasurementUpdate,
    PatternMeasurementUpdateRequest,
    PatternTechnicalApprovalRequest,
)
from app.services.approved_pattern_generation import (
    approve_generated_pattern,
    compare_pattern_versions,
    generate_approved_pattern,
    get_generated_pattern,
)
from app.services.pattern_draft_service import (
    approve_pattern_draft,
    get_pattern_draft,
    prepare_pattern_draft,
    update_pattern_measurements,
)
from tests.test_pattern_generation import _request


def _preparation_request():
    source_request = _request()
    extraction = source_request.measurement_extraction
    actual_labels = {
        "B1": "total length",
        "A2": "armpit height",
        "C7": "1/2 biceps 0,5 cm below armpit line",
        "C3": "1/2 sleeve opening",
    }
    for measurement in extraction.measurements:
        if measurement.pom in actual_labels:
            measurement.observations[0].description = actual_labels[
                measurement.pom
            ]
    extraction.measurements = [
        measurement
        for measurement in extraction.measurements
        if measurement.pom != "S1"
    ]

    for measurement in extraction.measurements:
        for observation in measurement.observations:
            for value in observation.size_values:
                value.unit = None

    chest = next(
        measurement
        for measurement in extraction.measurements
        if measurement.pom == "A1"
    )
    chest.flags = ["duplicate_ocr_observation"]
    chest.validation_status = "review_required"

    sleeve_opening = next(
        measurement
        for measurement in extraction.measurements
        if measurement.pom == "C3"
    )
    sleeve_opening.flags = ["possible_ocr_artifact"]
    sleeve_opening.validation_status = "review_required"
    alternate = sleeve_opening.observations[0].model_copy(deep=True)
    alternate.source.row_number = 99
    alternate.size_values[0].value = 7.0
    alternate.size_values[0].raw_value = "7.0"
    alternate.size_values[0].flags = ["possible_ocr_artifact"]
    alternate.size_values[0].validation_status = "review_required"
    sleeve_opening.observations.append(alternate)

    return PatternDraftPreparationRequest(
        size="M",
        measurement_extraction=extraction,
        measurement_unit_override="cm",
    )


class PatternWorkflowTests(unittest.TestCase):
    def test_prepare_review_approve_preserves_extraction_snapshot(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            database_url = (
                "sqlite:///"
                + (Path(directory) / "pattern-workflow.sqlite3").as_posix()
            )
            repository = PatternDraftRepository(database_url)
            cleanup.callback(repository.engine.dispose)
            request = _preparation_request()
            original_snapshot = request.measurement_extraction.model_dump(
                mode="json"
            )

            prepared = prepare_pattern_draft(
                repository,
                request,
                actor_subject="pattern-maker",
            )
            self.assertEqual(prepared.status, "measurements_incomplete")
            measurements = {
                measurement.dimension: measurement
                for measurement in prepared.measurements
            }
            self.assertEqual(measurements["shoulder_width"].status, "missing")
            self.assertEqual(measurements["half_chest"].value, 48.2)
            self.assertEqual(
                measurements["half_chest"].status,
                "review_required",
            )
            self.assertEqual(
                measurements["half_chest"].unit_source,
                "user_confirmed_override",
            )
            self.assertEqual(
                measurements["sleeve_opening_half_width"].value,
                10.0,
            )
            self.assertEqual(
                measurements["sleeve_opening_half_width"].status,
                "review_required",
            )
            self.assertIn(
                7.0,
                [
                    candidate.value
                    for candidate
                    in measurements["sleeve_opening_half_width"].candidates
                ],
            )

            repository.engine.dispose()
            repository = PatternDraftRepository(database_url)
            cleanup.callback(repository.engine.dispose)
            persisted = get_pattern_draft(repository, prepared.pattern_id)
            self.assertEqual(
                persisted.measurements[
                    0
                ].dimension,
                prepared.measurements[0].dimension,
            )
            stored = repository.get(prepared.pattern_id)
            self.assertEqual(
                stored["extraction_snapshot"],
                original_snapshot,
            )

            revised = update_pattern_measurements(
                repository,
                prepared.pattern_id,
                PatternMeasurementUpdateRequest(
                    updates=[
                        PatternMeasurementUpdate(
                            dimension="shoulder_width",
                            action="enter",
                            value=36.0,
                            unit="cm",
                            reason="Measured on approved sample",
                            source_note="Physical garment measurement",
                        )
                    ]
                ),
                actor_subject="pattern-maker",
            )
            shoulder = next(
                item for item in revised.measurements
                if item.dimension == "shoulder_width"
            )
            self.assertEqual(shoulder.origin, "manual")
            self.assertEqual(shoulder.status, "review_required")
            self.assertEqual(shoulder.entered_by, "pattern-maker")

            revised = update_pattern_measurements(
                repository,
                prepared.pattern_id,
                PatternMeasurementUpdateRequest(
                    updates=[
                        PatternMeasurementUpdate(
                            dimension=dimension,
                            action="confirm",
                            reason="Checked against the original tech pack",
                        )
                        for dimension in (
                            "shoulder_width",
                            "half_chest",
                            "sleeve_opening_half_width",
                        )
                    ]
                ),
                actor_subject="pattern-maker",
            )
            self.assertEqual(revised.status, "ready_for_approval")
            self.assertEqual(
                next(
                    item for item in revised.measurements
                    if item.dimension == "half_chest"
                ).origin,
                "ocr",
            )

            approved = approve_pattern_draft(
                repository,
                prepared.pattern_id,
                PatternDraftApprovalRequest(
                    construction=_request().construction,
                ),
                actor_subject="pattern-maker",
            )
            self.assertEqual(approved.status, "approved")
            self.assertEqual(approved.approved_by, "pattern-maker")
            self.assertEqual(
                repository.get(prepared.pattern_id)["extraction_snapshot"],
                original_snapshot,
            )
            first_version = generate_approved_pattern(
                repository,
                prepared.pattern_id,
                PatternGenerationRequest(),
                actor_subject="pattern-maker",
            )
            second_version = generate_approved_pattern(
                repository,
                prepared.pattern_id,
                PatternGenerationRequest(),
                actor_subject="pattern-maker",
            )
            self.assertEqual(first_version.version, 1)
            self.assertEqual(second_version.version, 2)
            self.assertTrue(first_version.geometry_valid)
            self.assertEqual(first_version.validation.status, "review_required")
            self.assertEqual(
                first_version.technical_approval_status,
                "not_approved",
            )
            warning_codes = [
                issue.code
                for issue in first_version.validation.issues
                if issue.severity == "warning"
            ]
            with self.assertRaises(HTTPException):
                approve_generated_pattern(
                    repository,
                    prepared.pattern_id,
                    1,
                    PatternTechnicalApprovalRequest(
                        reason="Reviewed generated geometry",
                    ),
                    actor_subject="technical-reviewer",
                )
            technically_approved = approve_generated_pattern(
                repository,
                prepared.pattern_id,
                1,
                PatternTechnicalApprovalRequest(
                    reason="Reviewed the seam compatibility warning",
                    acknowledged_warning_codes=warning_codes,
                ),
                actor_subject="technical-reviewer",
            )
            self.assertEqual(
                technically_approved.technical_approval_status,
                "approved",
            )
            self.assertFalse(technically_approved.production_ready)
            comparison = compare_pattern_versions(
                repository,
                prepared.pattern_id,
                1,
                2,
            )
            self.assertTrue(comparison.geometry_identical)
            self.assertEqual(comparison.measurement_changes, [])
            self.assertEqual(comparison.piece_changes, [])
            repository.engine.dispose()
            repository = PatternDraftRepository(database_url)
            cleanup.callback(repository.engine.dispose)
            persisted_approval = get_generated_pattern(
                repository,
                prepared.pattern_id,
                version=1,
            )
            self.assertEqual(
                persisted_approval["technical_approval"]["approved_by"],
                "technical-reviewer",
            )
            stored_generation = get_generated_pattern(
                repository,
                prepared.pattern_id,
                version=1,
            )
            self.assertEqual(
                stored_generation["approved_snapshot"]["source_extraction_id"],
                prepared.source_extraction_id,
            )
            self.assertIn("<svg", stored_generation["svg_content"])
            self.assertIn("SECTION", stored_generation["dxf_content"])
            self.assertTrue(
                any(
                    item["dimension"] == "shoulder_width"
                    and item["origin"] == "manual"
                    and item["entered_by"] == "pattern-maker"
                    for item in stored_generation["approved_snapshot"][
                        "measurements"
                    ]
                )
            )
            with self.assertRaises(HTTPException) as error:
                update_pattern_measurements(
                    repository,
                    prepared.pattern_id,
                    PatternMeasurementUpdateRequest(
                        updates=[
                            PatternMeasurementUpdate(
                                dimension="half_chest",
                                action="confirm",
                                reason="Late edit",
                            )
                        ]
                    ),
                    actor_subject="pattern-maker",
                )
            self.assertEqual(error.exception.status_code, 409)

    def test_approval_is_blocked_until_all_dimensions_are_verified(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            database_url = (
                "sqlite:///"
                + (Path(directory) / "pattern-workflow.sqlite3").as_posix()
            )
            repository = PatternDraftRepository(database_url)
            cleanup.callback(repository.engine.dispose)
            prepared = prepare_pattern_draft(
                repository,
                _preparation_request(),
                actor_subject="pattern-maker",
            )

            with self.assertRaises(HTTPException) as generation_error:
                generate_approved_pattern(
                    repository,
                    prepared.pattern_id,
                    PatternGenerationRequest(),
                    actor_subject="pattern-maker",
                )
            self.assertEqual(generation_error.exception.status_code, 409)

            with self.assertRaises(HTTPException) as error:
                approve_pattern_draft(
                    repository,
                    prepared.pattern_id,
                    PatternDraftApprovalRequest(
                        construction=_request().construction,
                    ),
                    actor_subject="pattern-maker",
                )
            self.assertEqual(error.exception.status_code, 409)
            self.assertIn(
                "shoulder_width",
                error.exception.detail["measurements"],
            )


if __name__ == "__main__":
    unittest.main()
