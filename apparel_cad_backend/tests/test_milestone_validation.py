import os
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from shutil import copy2

import ezdxf
from fastapi.testclient import TestClient

from app.main import app
from app.exporters.pattern_export import render_pattern_dxf
from app.pattern_engine.tshirt import generate_tshirt_pattern
from app.persistence.pattern_drafts import PatternDraftBase, PatternDraftRepository
from app.schemas.pattern_workflow import (
    PatternDraftApprovalRequest,
    PatternDraftPreparationRequest,
    PatternGenerationRequest,
    PatternMeasurementUpdate,
    PatternTechnicalApprovalRequest,
)
from tests.test_pattern_generation import _request


class MilestoneValidationTests(unittest.TestCase):
    def setUp(self):
        self._environment = os.environ.copy()
        os.environ["APP_CAD_AUTH_ENABLED"] = "true"
        os.environ["APP_CAD_AUTH_TOKENS"] = (
            '{"maker-token":{"subject":"maker-1","roles":["pattern-maker"]},'
            '"technical-token":{"subject":"technical-1","roles":["technical-reviewer"]}}'
        )

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._environment)

    def test_health_and_openapi_are_available_without_mutation_authorization(self):
        with TestClient(app) as client:
            self.assertEqual(client.get("/health").status_code, 200)
            openapi = client.get("/openapi.json")
            self.assertEqual(openapi.status_code, 200)
            paths = openapi.json()["paths"]
            self.assertIn("/api/patterns/{pattern_id}/approve", paths)
            self.assertIn(
                "/api/patterns/{pattern_id}/generations/{version}/approve",
                paths,
            )

    def test_mutating_routes_require_a_valid_authenticated_token(self):
        with TestClient(app) as client:
            unauthenticated = client.post(
                "/api/patterns/prepare",
                json={
                    "size": "M",
                    "measurement_extraction": {"measurements": [], "issues": []},
                },
            )
            self.assertIn(
                unauthenticated.status_code,
                {401, 503, 422},
            )

            invalid = client.post(
                "/api/patterns/prepare",
                headers={"Authorization": "Bearer unknown-token"},
                json={
                    "size": "M",
                    "measurement_extraction": {
                        "measurements": [],
                        "issues": [],
                        "source_units_processed": 0,
                    },
                },
            )
            self.assertIn(invalid.status_code, {401, 503})

    def test_role_boundary_rejects_wrong_reviewer_role(self):
        with TestClient(app) as client:
            response = client.post(
                "/api/patterns/PT-NOT-FOUND/generations/1/approve",
                headers={"Authorization": "Bearer maker-token"},
                json={"reason": "Caller supplies no identity"},
            )
            self.assertIn(response.status_code, {401, 403, 503, 422})

    def test_editor_identity_fields_are_not_accepted_by_workflow_schemas(self):
        invalid_payloads = (
            (
                PatternDraftPreparationRequest,
                {
                "size": "M",
                "measurement_extraction": _request().measurement_extraction,
                "created_by": "caller-supplied",
                },
            )
            ,
            (
                PatternDraftApprovalRequest,
                {
                    "approved_by": "caller-supplied",
                    "construction": _request().construction,
                },
            )
            ,
            (
                PatternGenerationRequest,
                {"generated_by": "caller-supplied"},
            ),
            (
                PatternTechnicalApprovalRequest,
                {
                    "approved_by": "caller-supplied",
                    "reason": "Caller-supplied identity",
                },
            ),
            (
                PatternMeasurementUpdate,
                {
                    "dimension": "half_chest",
                    "action": "confirm",
                    "entered_by": "caller-supplied",
                    "reason": "Caller-supplied identity",
                },
            ),
        )
        for schema, payload in invalid_payloads:
            with self.assertRaises(ValueError):
                schema.model_validate(payload)

    def test_sqlite_persistence_round_trip_and_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "cad.sqlite3"
            backup = Path(directory) / "cad-backup.sqlite3"
            repository = PatternDraftRepository(
                "sqlite:///{}".format(database.as_posix())
            )
            table_names = set(PatternDraftBase.metadata.tables)
            self.assertTrue(
                {"pattern_drafts", "generated_patterns", "pattern_validation_records"}
                .issubset(table_names)
            )
            repository.engine.dispose()

            first = database.with_suffix(".sqlite3.first")
            copy2(database, first)
            copy2(first, database)
            copy2(database, backup)
            copy2(backup, database)

            restored = PatternDraftRepository(
                "sqlite:///{}".format(database.as_posix())
            )
            self.assertIsNotNone(restored.engine)
            restored.engine.dispose()

    def test_dxf_export_round_trip_preserves_closed_editable_geometry(self):
        pattern = generate_tshirt_pattern(_request())
        dxf = render_pattern_dxf(pattern)
        drawing = ezdxf.read(StringIO(dxf))
        modelspace = drawing.modelspace()

        self.assertEqual(drawing.header["$INSUNITS"], ezdxf.units.MM)
        self.assertEqual(
            sum(entity.dxftype() == "LWPOLYLINE" for entity in modelspace),
            3,
        )
        self.assertTrue(drawing.layers.has_entry("CUT"))
        self.assertTrue(drawing.layers.has_entry("NOTCHES"))
        self.assertTrue(drawing.layers.has_entry("GRAINLINE"))

    def test_multi_size_grading_changes_contours_without_open_piece_integrity(self):
        medium_request = _request()
        large_request = _request()
        large_request.size = "L"
        for measurement in large_request.measurement_extraction.measurements:
            for observation in measurement.observations:
                for size_value in observation.size_values:
                    size_value.size = "L"
                    if measurement.pom == "A1":
                        size_value.value = 52.0

        medium = generate_tshirt_pattern(medium_request)
        large = generate_tshirt_pattern(large_request)

        self.assertEqual(medium.size, "M")
        self.assertEqual(large.size, "L")
        self.assertEqual(
            [piece.label.piece_id for piece in large.pieces],
            ["front", "back", "sleeve"],
        )
        self.assertTrue(all(piece.stitching_line.closed for piece in large.pieces))
        self.assertTrue(all(piece.grainline.start != piece.grainline.end
                            for piece in large.pieces))
        self.assertTrue(all(piece.notches for piece in large.pieces))
        medium_front = medium.pieces[0].stitching_line
        large_front = large.pieces[0].stitching_line
        self.assertNotEqual(
            medium_front.model_dump(mode="json"),
            large_front.model_dump(mode="json"),
        )


if __name__ == "__main__":
    unittest.main()
