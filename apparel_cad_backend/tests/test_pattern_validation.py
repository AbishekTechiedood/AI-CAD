import unittest
from unittest.mock import Mock

from app.exporters.pattern_export import render_pattern_dxf
from app.pattern_engine.tshirt import generate_tshirt_pattern
from app.services.approved_pattern_generation import compare_pattern_versions
from app.services.pattern_validation import validate_pattern_geometry
from tests.test_pattern_generation import _request


class PatternValidationTests(unittest.TestCase):
    def test_validates_geometry_and_dxf_round_trip(self):
        pattern = generate_tshirt_pattern(_request())
        report = validate_pattern_geometry(
            pattern,
            render_pattern_dxf(pattern),
        )

        self.assertEqual(report.status, "review_required")
        self.assertTrue(
            any(issue.code == "seam_length_mismatch" for issue in report.issues)
        )
        self.assertFalse(
            any(issue.severity == "error" for issue in report.issues)
        )

    def test_unreadable_dxf_blocks_validation(self):
        pattern = generate_tshirt_pattern(_request())
        report = validate_pattern_geometry(pattern, "not a DXF document")

        self.assertEqual(report.status, "failed")
        self.assertIn("dxf_unreadable", {issue.code for issue in report.issues})

    def test_comparison_reports_measurement_and_piece_changes(self):
        before = generate_tshirt_pattern(_request())
        after = before.model_copy(deep=True)
        after.measurement_inputs[0].value_mm += 10
        after.pieces[0].cutting_outline[0].x += 2
        repository = Mock()
        repository.get_generation.side_effect = [
            {"geometry_json": before.model_dump(mode="json")},
            {"geometry_json": after.model_dump(mode="json")},
        ]

        comparison = compare_pattern_versions(repository, "PT-123", 1, 2)

        self.assertFalse(comparison.geometry_identical)
        self.assertEqual(
            comparison.measurement_changes[0].dimension,
            "half_chest",
        )
        self.assertEqual(
            comparison.piece_changes[0].changed_components,
            ["cutting_outline"],
        )


if __name__ == "__main__":
    unittest.main()
