import asyncio
import io
import unittest
from unittest.mock import patch

from fastapi import UploadFile
from openpyxl import Workbook

from app.api.measurement_upload import upload_measurement_sheet
from app.services.document_classifier import classify_document_text
from app.services.measurement_extractor import extract_techpack_measurements
from app.services.measurement_validation import validate_measurement_extraction
from app.services.pdf_extractor import extract_pdf_pages


class TechPackUploadTests(unittest.TestCase):
    def test_workbook_upload_processes_each_sheet_as_one_pack(self):
        workbook = Workbook()
        workbook.active.title = "Measurements"
        workbook.active.append(["Chest", 100])
        details = workbook.create_sheet("Construction")
        details.append(["Seam allowance", "1 cm"])
        contents = io.BytesIO()
        workbook.save(contents)
        contents.seek(0)

        result = asyncio.run(
            upload_measurement_sheet(
                UploadFile(
                    filename="shirt-tech-pack.xlsx",
                    file=contents,
                )
            )
        )

        self.assertEqual(
            result["pack_summary"],
            {"unit_type": "sheet", "units_processed": 2},
        )
        self.assertIn("Sheet: Measurements", result["extracted_text"])
        self.assertIn("Sheet: Construction", result["extracted_text"])
        classifications = result["document_classification"]["units"]
        self.assertEqual(classifications[0]["worksheet_name"], "Measurements")
        self.assertEqual(
            classifications[0]["classifications"][0]["label"],
            "measurement_sheet",
        )
        self.assertEqual(classifications[1]["worksheet_name"], "Construction")
        self.assertEqual(
            classifications[1]["classifications"][0]["label"],
            "construction",
        )
        extracted = result["measurement_extraction"]["measurements"]
        chest = next(item for item in extracted if item["pom"] == "Chest")
        self.assertEqual(chest["observations"][0]["size_values"][0]["value"], 100.0)
        self.assertEqual(
            chest["observations"][0]["source"]["worksheet_name"],
            "Measurements",
        )
        self.assertEqual(result["extraction_status"], "measurements_found")

    def test_pdf_classifies_each_page_and_keeps_unrecognized_pages(self):
        pages = [
            "Page 1:\nTechnical sketch, collar construction, topstitching",
            "Page 2:\nInternal note with no garment details",
        ]
        with patch(
            "app.api.measurement_upload.extract_pdf_pages",
            return_value=pages,
        ):
            result = asyncio.run(
                upload_measurement_sheet(
                    UploadFile(filename="pack.pdf", file=io.BytesIO(b"pdf"))
                )
            )

        units = result["document_classification"]["units"]
        self.assertEqual([unit["page_number"] for unit in units], [1, 2])
        self.assertEqual(
            {item["label"] for item in units[0]["classifications"]},
            {"technical_sketch", "construction", "stitch_details"},
        )
        self.assertEqual(
            units[1]["classifications"],
            [{"label": "unrecognized", "confidence": 0.0}],
        )
        self.assertIn("Page 2:", result["extracted_text"])

    def test_classifier_covers_supported_tech_pack_categories(self):
        text = (
            "Front and back garment sketch. Measurement specification: chest 100. "
            "Size grading chart. Fabric composition, 240 GSM. Collar and cuff details. "
            "Stitching specifications, buttons and zipper details, color variations."
        )

        classifications = classify_document_text(text)

        self.assertEqual(
            {item["label"] for item in classifications},
            {
                "technical_sketch",
                "measurement_sheet",
                "grading",
                "fabric_specification",
                "construction",
                "stitch_details",
                "trims",
                "colorways",
            },
        )
        self.assertTrue(
            all(0.0 <= item["confidence"] <= 1.0 for item in classifications)
        )
        fabric = next(
            item for item in classifications
            if item["label"] == "fabric_specification"
        )
        self.assertGreater(fabric["confidence"], 0.55)

    def test_classifier_requires_specific_fabric_evidence(self):
        boilerplate_header = (
            "MODEL T-Shirt\nDESIGNER Name\n"
            "COMPOSITION / WEAVE\n100% Cotton / as swatch\nLINE Akademia"
        )
        self.assertEqual(
            classify_document_text("Composition / Weave"),
            [{"label": "unrecognized", "confidence": 0.0}],
        )
        self.assertEqual(
            classify_document_text(boilerplate_header),
            [{"label": "unrecognized", "confidence": 0.0}],
        )
        fabric_classification = classify_document_text(
            "Element | Material | Weave | Composition\n"
            "Main fabric | Knitted | as swatch | 100% Cotton"
        )
        self.assertEqual(
            fabric_classification[0]["label"],
            "fabric_specification",
        )
        self.assertGreater(fabric_classification[0]["confidence"], 0.55)
        explicit_composition = classify_document_text(
            "Composition: 100% Cotton"
        )
        self.assertEqual(
            explicit_composition[0]["label"],
            "fabric_specification",
        )

    def test_measurement_validation_flags_artifacts_and_size_anomalies(self):
        page = (
            "SIZE\n128\n134\n140\n146\n152\n158\n164\nTol.\n"
            "A1\n1/2 chest\n41.8\n43.4\n45\n46.6\n48.2\n49.8\n51.4\n0.7\n"
            "A1\n1/2 chest\n41.8\n43.4\n45\n46.6\n438.2\n49.8\n51.4\n0.7\n"
            "C10\nsleeve length\n36.4\n38\n39.6\n41.2\n24.8\n44.4\n46\n1.0"
        )
        extracted = extract_techpack_measurements(
            [{"unit_type": "page", "page_number": 10, "extracted_text": page}]
        )

        validated, summary = validate_measurement_extraction(extracted)
        measurements = {item.pom: item for item in validated.measurements}
        chest = measurements["A1"]
        c10 = measurements["C10"]

        self.assertIn("possible_ocr_artifact", chest.flags)
        self.assertIn("possible_anomalous_value", chest.flags)
        self.assertEqual(
            [
                value.value
                for observation in chest.observations
                for value in observation.size_values
            ],
            [41.8, 43.4, 45.0, 46.6, 48.2, 49.8, 51.4,
             41.8, 43.4, 45.0, 46.6, 438.2, 49.8, 51.4],
        )
        c10_anomaly = c10.observations[0].size_values[4]
        self.assertEqual(c10_anomaly.value, 24.8)
        self.assertIn("possible_anomalous_value", c10_anomaly.flags)
        self.assertTrue(
            any(
                issue.issue == "possible_ocr_artifact"
                and issue.pom == "A1"
                and issue.source_page == 10
                and issue.observed_value == "438.2"
                for issue in summary.issues
            )
        )
        self.assertTrue(
            any(
                issue.issue == "possible_anomalous_value"
                and issue.pom == "C10"
                and issue.size == "152"
                and issue.observed_value == "24.8"
                for issue in summary.issues
            )
        )
        anomalies = [
            (issue.pom, issue.size, issue.observed_value)
            for issue in summary.issues
            if issue.issue == "possible_anomalous_value"
        ]
        self.assertEqual(
            anomalies,
            [("A1", "152", "438.2"), ("C10", "152", "24.8")],
        )

    def test_exact_ocr_observations_merge_without_losing_sources(self):
        page = (
            "SIZE\n128\n134\n140\nTol.\n"
            "A1\n1/2 chest\n41.8\n43.4\n45\n0.7\n"
            "A1\n1/2 chest\n41.8\n43.4\n45\n0.7"
        )
        extracted = extract_techpack_measurements(
            [{"unit_type": "page", "page_number": 3, "extracted_text": page}]
        )

        validated, summary = validate_measurement_extraction(extracted)
        chest = validated.measurements[0]

        self.assertEqual(len(chest.observations), 1)
        self.assertEqual(len(chest.observations[0].source_references), 2)
        self.assertIn("duplicate_ocr_observation", chest.flags)
        self.assertTrue(
            any(issue.issue == "duplicate_ocr_observation" for issue in summary.issues)
        )

    def test_record_without_readable_numeric_values_counts_as_unreadable(self):
        extracted = extract_techpack_measurements(
            [
                {
                    "unit_type": "page",
                    "page_number": 2,
                    "extracted_text": (
                        "POM | Description | XS | S\n"
                        "Waist | Waist width | ?? | -"
                    ),
                }
            ]
        )

        validated, summary = validate_measurement_extraction(extracted)

        self.assertEqual(validated.measurements[0].validation_status, "unreadable")
        self.assertEqual(summary.unreadable_records, 1)

    def test_pdf_pages_include_ocr_for_mixed_and_scanned_pages(self):
        class FakePage:
            def __init__(self, text, images):
                self.text = text
                self.images = images

            def get_text(self, _):
                return self.text

            def get_images(self, full):
                self.assert_full = full
                return self.images

            def get_pixmap(self, dpi):
                self.assert_dpi = dpi
                return object()

        class FakeDocument(list):
            def close(self):
                self.closed = True

        document = FakeDocument(
            [
                FakePage("Digital cover text", [(1,)]),
                FakePage("Searchable specification", []),
                FakePage("", []),
            ]
        )
        with (
            patch("app.services.pdf_extractor.fitz.open", return_value=document),
            patch(
                "app.services.pdf_extractor._ocr_page",
                side_effect=["Image table text", "Scanned page text"],
            ) as ocr,
        ):
            pages = extract_pdf_pages(b"pdf")

        self.assertEqual(len(pages), 3)
        self.assertEqual(
            pages[0],
            "Page 1:\nDigital cover text\nImage table text",
        )
        self.assertEqual(pages[1], "Page 2:\nSearchable specification")
        self.assertEqual(pages[2], "Page 3:\nScanned page text")
        self.assertEqual(ocr.call_count, 2)
        self.assertTrue(document.closed)

    def test_measurement_tables_preserve_sizes_units_tolerance_and_review_flags(self):
        classified_units = [
            {
                "unit_type": "worksheet",
                "worksheet_name": "Measurements",
                "classifications": [{"label": "measurement_sheet", "confidence": 0.8}],
                "table_rows": [
                    {
                        "row_number": 1,
                        "cells": [
                            "POM", "Description", "Unit", "XS", "S",
                            "Tolerance", "Method",
                        ],
                    },
                    {
                        "row_number": 2,
                        "cells": [
                            "Chest", "Chest width", "cm", "40", "42",
                            "+/- 1 cm", "Measure flat",
                        ],
                    },
                    {
                        "row_number": 3,
                        "cells": [
                            "Chest", "Chest width", "cm", "41", "43",
                            "+/- 1 cm", "Measure flat",
                        ],
                    },
                    {
                        "row_number": 4,
                        "cells": [
                            "Sleeve length", "Sleeve length", "", "60 cm",
                            "24 in", "", "",
                        ],
                    },
                    {
                        "row_number": 5,
                        "cells": [
                            "POM", "Description", "Unit", "XS", "S",
                            "Tolerance", "Method",
                        ],
                    },
                    {
                        "row_number": 6,
                        "cells": [
                            "Waist", "Waist width", "cm", "", "??", "", "",
                        ],
                    },
                ],
            }
        ]

        result = extract_techpack_measurements(classified_units)
        measurements = {item.pom: item for item in result.measurements}

        chest = measurements["Chest"]
        self.assertIn("duplicate_pom", chest.flags)
        self.assertIn("conflicting_values", chest.flags)
        self.assertEqual(
            [value.value for observation in chest.observations for value in observation.size_values],
            [40.0, 42.0, 41.0, 43.0],
        )
        self.assertTrue(
            all(
                observation.tolerance.plus == 1.0
                and observation.tolerance.minus == 1.0
                and observation.measurement_method == "Measure flat"
                for observation in chest.observations
            )
        )

        sleeve = measurements["Sleeve length"].observations[0].size_values
        self.assertEqual([(value.value, value.unit) for value in sleeve], [
            (60.0, "cm"),
            (24.0, "in"),
        ])

        waist = measurements["Waist"]
        self.assertIn("missing_value", waist.flags)
        self.assertIn("unreadable_value", waist.flags)
        self.assertEqual(waist.observations[0].size_values[0].value, None)
        self.assertIsNone(waist.observations[0].size_values[1].value)
        self.assertTrue(waist.observations[0].size_values[1].needs_review)
        self.assertEqual(waist.observations[0].source.table_index, 2)

    def test_measurements_continue_across_pages_with_sources(self):
        result = extract_techpack_measurements(
            [
                {
                    "unit_type": "page",
                    "page_number": 3,
                    "extracted_text": (
                        "POM | Description | XS | S\n"
                        "Chest | Half chest | 40 | 42"
                    ),
                },
                {
                    "unit_type": "page",
                    "page_number": 4,
                    "extracted_text": "Chest | Half chest | 41 | 43",
                },
            ]
        )

        chest = result.measurements[0]
        self.assertEqual(chest.pom, "Chest")
        self.assertIn("conflicting_values", chest.flags)
        self.assertEqual(
            {
                observation.source.page_number
                for observation in chest.observations
            },
            {3, 4},
        )

    def test_scanned_vertical_size_table_is_extracted_without_guessing_units(self):
        result = extract_techpack_measurements(
            [
                {
                    "unit_type": "page",
                    "page_number": 10,
                    "extracted_text": (
                        "SIZE\n128-164\n128\n134\n140\n146\n152\n158\n164\nTol.\n"
                        "A1\n1/2 chest\n41.8\n43.4\n45\n46.6\n48.2\n49.8\n51.4\n0.7\n"
                        "C1\nsleeve length\n39.7\n41.7\n43.7\n45.7\n47.7\n49.7\n"
                        "51.7\n1.0"
                    ),
                }
            ]
        )

        measurements = {item.pom: item for item in result.measurements}
        chest = measurements["A1"].observations[0]
        self.assertEqual(chest.description, "1/2 chest")
        self.assertEqual(
            [value.value for value in chest.size_values],
            [41.8, 43.4, 45.0, 46.6, 48.2, 49.8, 51.4],
        )
        self.assertTrue(all(value.unit is None for value in chest.size_values))
        self.assertEqual(chest.tolerance.raw, "0.7")
        self.assertEqual(chest.source.page_number, 10)
        self.assertEqual(
            [value.size for value in chest.size_values],
            ["128", "134", "140", "146", "152", "158", "164"],
        )

    def test_vertical_size_table_does_not_create_legacy_single_value(self):
        page = (
            "Page 1:\nSIZE\n128-164\n128\n134\n140\n146\n152\n158\n164\nTol.\n"
            "A1\n1/2 chest\n41.8\n43.4\n45\n46.6\n48.2\n49.8\n51.4\n0.7"
        )
        with patch(
            "app.api.measurement_upload.extract_pdf_pages",
            return_value=[page],
        ):
            result = asyncio.run(
                upload_measurement_sheet(
                    UploadFile(filename="size-chart.pdf", file=io.BytesIO(b"pdf"))
                )
            )

        self.assertEqual(result["parsed_measurements"], {})
        self.assertEqual(
            result["measurement_extraction"]["measurements"][0]["pom"],
            "A1",
        )
        self.assertEqual(
            result["measurement_validation"]["total_records"],
            1,
        )
        self.assertEqual(
            result["measurement_validation"]["validated_records"],
            1,
        )
        self.assertEqual(result["extraction_status"], "measurements_found")

    def test_vertical_ocr_normalizes_code_confusion_and_ignores_empty_fragments(self):
        result = extract_techpack_measurements(
            [
                {
                    "unit_type": "page",
                    "page_number": 10,
                    "extracted_text": (
                        "SIZE\n128\n134\n140\nTol.\n"
                        "A1\n1/2 chest\n41.8\n43.4\n45\n0.7\n"
                        "Al\n1/2 chest\n41.8\n44.4\n45\n0.7\n"
                        "m4"
                    ),
                }
            ]
        )

        self.assertEqual(len(result.measurements), 1)
        chest = result.measurements[0]
        self.assertEqual(chest.pom, "A1")
        self.assertEqual(len(chest.observations), 2)
        self.assertIn("duplicate_pom", chest.flags)
        self.assertIn("conflicting_values", chest.flags)

    def test_ocr_text_is_consumed_from_classified_page_content(self):
        result = extract_techpack_measurements(
            [
                {
                    "unit_type": "page",
                    "page_number": 2,
                    "classifications": [
                        {"label": "measurement_sheet", "confidence": 0.7}
                    ],
                    "extracted_text": "Chest: 98 cm",
                }
            ]
        )

        self.assertEqual(result.measurements[0].pom, "Chest")
        self.assertEqual(
            result.measurements[0].observations[0].size_values[0].value,
            98.0,
        )
        self.assertEqual(
            result.measurements[0].observations[0].source.page_number,
            2,
        )

    def test_conflicting_measurements_are_not_exposed_as_legacy_single_values(self):
        with patch(
            "app.api.measurement_upload.extract_pdf_pages",
            return_value=[
                "Page 1:\nChest: 40 cm\nChest: 42 cm",
            ],
        ):
            result = asyncio.run(
                upload_measurement_sheet(
                    UploadFile(filename="measurements.pdf", file=io.BytesIO(b"pdf"))
                )
            )

        self.assertNotIn("chest", result["parsed_measurements"])
        self.assertEqual(result["extraction_status"], "manual_review_required")
        chest = result["measurement_extraction"]["measurements"][0]
        self.assertIn("conflicting_values", chest["flags"])
        self.assertEqual(
            [
                value["value"]
                for observation in chest["observations"]
                for value in observation["size_values"]
            ],
            [40.0, 42.0],
        )


if __name__ == "__main__":
    unittest.main()
