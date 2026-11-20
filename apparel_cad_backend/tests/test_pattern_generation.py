import asyncio
import json
import unittest
from io import BytesIO, StringIO
from zipfile import ZipFile

import ezdxf

from app.api.pattern_making import (
    generate_tshirt_pattern_files,
    generate_tshirt_pattern_from_extraction,
)
from app.exporters.pattern_export import (
    render_pattern_dxf,
    render_pattern_svg,
)
from app.pattern_engine.tshirt import generate_tshirt_pattern
from app.schemas.pattern import (
    PatternConstruction,
    PatternMeasurementMapping,
    SeamAllowanceSettings,
    TShirtPatternFromExtractionRequest,
    TShirtPatternRequest,
)
from app.schemas.techpack_measurement import (
    MeasurementObservation,
    MeasurementSource,
    SizeMeasurement,
    TechPackMeasurement,
    TechPackMeasurementExtraction,
)
from app.services.measurement_mapping import PatternMeasurementError


_DIMENSIONS = {
    "half_chest": ("A1", "Half chest", 48.2),
    "body_length": ("B1", "Body length", 68.0),
    "shoulder_width": ("S1", "Shoulder width", 42.0),
    "armhole_depth": ("A2", "Armhole depth", 20.0),
    "neck_width": ("N1", "Neck width", 16.0),
    "front_neck_depth": ("D3", "Front neck depth", 7.0),
    "back_neck_depth": ("D4", "Back neck depth", 2.0),
    "sleeve_length": ("C1", "Sleeve length", 21.0),
    "bicep_half_width": ("C7", "Half bicep width", 18.0),
    "sleeve_opening_half_width": ("C3", "Half sleeve opening", 10.0),
}


def _request() -> TShirtPatternRequest:
    measurements = []
    mapping = {}
    for row_number, (dimension, data) in enumerate(_DIMENSIONS.items(), start=1):
        pom, description, value = data
        mapping[dimension] = pom
        source = MeasurementSource(
            unit_type="worksheet",
            worksheet_name="Verified measurements",
            table_index=1,
            row_number=row_number,
        )
        measurements.append(TechPackMeasurement(
            pom=pom,
            observations=[
                MeasurementObservation(
                    description=description,
                    size_values=[
                        SizeMeasurement(
                            size="M",
                            value=value,
                            unit="cm",
                            raw_value=str(value),
                            validation_status="verified",
                            confidence=0.95,
                        )
                    ],
                    source=source,
                    source_references=[source],
                )
            ],
            validation_status="verified",
            confidence=0.95,
        ))

    return TShirtPatternRequest(
        size="M",
        measurement_extraction=TechPackMeasurementExtraction(
            measurements=measurements,
            issues=[],
            source_units_processed=1,
        ),
        measurement_mapping=mapping,
        construction=PatternConstruction(
            unit="cm",
            shoulder_drop=2.0,
            sleeve_cap_height=12.0,
            sleeve_cap_ease=1.5,
            seam_match_tolerance=5.0,
            notch_depth=0.4,
            seam_allowances={
                "fold": 0.0,
                "hem": 2.5,
                "side": 1.0,
                "shoulder": 1.0,
                "armhole": 1.0,
                "neckline": 0.7,
                "sleeve_side": 1.0,
                "sleeve_cap": 1.0,
                "sleeve_opening": 2.5,
            },
        ),
    )


class PatternGenerationTests(unittest.TestCase):
    def test_openapi_input_schemas_expose_named_mapping_keys(self):
        mapping_fields = set(
            PatternMeasurementMapping.model_json_schema()["properties"]
        )
        allowance_fields = set(
            SeamAllowanceSettings.model_json_schema()["properties"]
        )

        self.assertEqual(mapping_fields, set(_DIMENSIONS))
        self.assertEqual(
            allowance_fields,
            {
                "fold",
                "hem",
                "side",
                "shoulder",
                "armhole",
                "neckline",
                "sleeve_side",
                "sleeve_cap",
                "sleeve_opening",
            },
        )

    def test_generates_three_closed_piece_geometries_in_millimeters(self):
        pattern = generate_tshirt_pattern(_request())

        self.assertEqual(pattern.drafting_profile, "basic_tshirt_v1")
        self.assertEqual(pattern.unit, "mm")
        self.assertEqual(
            [piece.label.piece_id for piece in pattern.pieces],
            ["front", "back", "sleeve"],
        )
        self.assertTrue(pattern.geometry_valid)
        self.assertFalse(pattern.production_ready)
        self.assertTrue(
            all(piece.stitching_line.closed for piece in pattern.pieces)
        )
        self.assertTrue(
            all(piece.grainline.start != piece.grainline.end
                for piece in pattern.pieces)
        )
        self.assertTrue(
            all(piece.notches for piece in pattern.pieces)
        )
        self.assertTrue(all(not piece.darts for piece in pattern.pieces))
        self.assertEqual(len(pattern.measurement_inputs), 10)
        self.assertEqual(
            pattern.measurement_inputs[0].source_references[0].row_number,
            1,
        )
        self.assertIn(
            "seam_length_mismatch",
            {issue.code for issue in pattern.validation_issues},
        )

    def test_seam_allowances_are_converted_and_retained_by_seam_type(self):
        pattern = generate_tshirt_pattern(_request())
        front = pattern.pieces[0]

        self.assertEqual(front.seam_allowances_mm["fold"], 0.0)
        self.assertEqual(front.seam_allowances_mm["hem"], 25.0)
        self.assertEqual(front.seam_allowances_mm["side"], 10.0)
        self.assertNotEqual(
            front.seam_allowances_mm["hem"],
            front.seam_allowances_mm["neckline"],
        )

    def test_rejects_measurements_that_need_review(self):
        request = _request()
        request.measurement_extraction.measurements[0].validation_status = (
            "review_required"
        )

        with self.assertRaises(PatternMeasurementError):
            generate_tshirt_pattern(request)

    def test_does_not_infer_missing_measurement_units(self):
        request = _request()
        request.measurement_extraction.measurements[0].observations[
            0
        ].size_values[0].unit = None

        with self.assertRaises(PatternMeasurementError):
            generate_tshirt_pattern(request)

    def test_svg_and_dxf_exports_keep_editable_geometry(self):
        pattern = generate_tshirt_pattern(_request())
        svg = render_pattern_svg(pattern)
        dxf = render_pattern_dxf(pattern)
        drawing = ezdxf.read(StringIO(dxf))
        modelspace = drawing.modelspace()

        self.assertIn("<svg", svg)
        self.assertIn('class="cut"', svg)
        self.assertIn('class="stitch"', svg)
        self.assertIn(" C ", svg)
        self.assertGreater(
            sum(entity.dxftype() == "SPLINE" for entity in modelspace),
            0,
        )
        self.assertEqual(
            sum(entity.dxftype() == "LWPOLYLINE" for entity in modelspace),
            3,
        )
        self.assertTrue(drawing.layers.has_entry("CUT"))
        self.assertTrue(drawing.layers.has_entry("NOTCHES"))
        self.assertTrue(drawing.layers.has_entry("GRAINLINE"))
        self.assertEqual(drawing.header["$INSUNITS"], ezdxf.units.MM)

    def test_api_packages_json_svg_and_dxf_exports(self):
        response = generate_tshirt_pattern_files(_request())

        async def collect_body():
            return b"".join([
                chunk async for chunk in response.body_iterator
            ])

        archive_bytes = asyncio.run(collect_body())
        with ZipFile(BytesIO(archive_bytes)) as archive:
            self.assertEqual(
                set(archive.namelist()),
                {
                    "basic_tshirt_pattern.json",
                    "basic_tshirt_pattern.svg",
                    "basic_tshirt_pattern.dxf",
                },
            )
            geometry = json.loads(
                archive.read("basic_tshirt_pattern.json")
            )
            self.assertEqual(
                [piece["label"]["piece_id"] for piece in geometry["pieces"]],
                ["front", "back", "sleeve"],
            )
        self.assertEqual(response.media_type, "application/zip")

    def test_api_generates_pattern_from_extracted_measurements_without_manual_mapping(
        self,
    ):
        source_request = _request()
        actual_labels = {
            "B1": "total length",
            "A2": "armpit height",
            "C7": "1/2 biceps 0,5 cm below armpit line",
            "C3": "1/2 sleeve opening",
        }
        for measurement in source_request.measurement_extraction.measurements:
            if measurement.pom in actual_labels:
                measurement.observations[0].description = actual_labels[
                    measurement.pom
                ]
            for observation in measurement.observations:
                for value in observation.size_values:
                    value.unit = None

        request = TShirtPatternFromExtractionRequest(
            size=source_request.size,
            measurement_extraction=source_request.measurement_extraction,
            measurement_unit_override="cm",
            construction=source_request.construction,
        )
        response = generate_tshirt_pattern_from_extraction(request)

        async def collect_body():
            return b"".join([
                chunk async for chunk in response.body_iterator
            ])

        archive_bytes = asyncio.run(collect_body())
        with ZipFile(BytesIO(archive_bytes)) as archive:
            geometry = json.loads(
                archive.read("basic_tshirt_pattern.json")
            )

        mapped = {
            item["dimension"]: item
            for item in geometry["measurement_inputs"]
        }
        self.assertEqual(len(mapped), len(_DIMENSIONS))
        self.assertEqual(mapped["half_chest"]["pom"], "A1")
        self.assertEqual(mapped["half_chest"]["value_mm"], 482.0)
        self.assertEqual(mapped["half_chest"]["unit_used"], "cm")
        self.assertEqual(
            mapped["half_chest"]["unit_source"],
            "user_confirmed_override",
        )
        self.assertEqual(
            mapped["half_chest"]["source_references"][0]["worksheet_name"],
            "Verified measurements",
        )

    def test_api_accepts_exact_mapping_override_for_nonstandard_description(self):
        source_request = _request()
        source_request.measurement_extraction.measurements[
            0
        ].observations[0].description = "Garment width"
        request = TShirtPatternFromExtractionRequest(
            size=source_request.size,
            measurement_extraction=source_request.measurement_extraction,
            measurement_mapping={"half_chest": "A1"},
            construction=source_request.construction,
        )

        response = generate_tshirt_pattern_from_extraction(request)
        self.assertEqual(response.media_type, "application/zip")


if __name__ == "__main__":
    unittest.main()
