import asyncio
import io
import unittest
from unittest.mock import patch

from fastapi import UploadFile
from openpyxl import Workbook

from app.api.measurement_upload import upload_measurement_sheet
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


if __name__ == "__main__":
    unittest.main()
