import re

import cv2
import numpy as np
import pytesseract


_MEASUREMENT_FIELDS = {
    "neck": "neck",
    "chest": "chest",
    "waist": "waist",
    "hip": "hip",
    "shoulder": "shoulder",
    "sleeve length": "sleeve_length",
    "bicep": "bicep",
    "wrist": "wrist",
    "shirt length": "shirt_length",
    "armhole depth": "armhole_depth",
    "front length": "front_length",
    "back length": "back_length",
}


def extract_table_measurements(
    image: np.ndarray,
    crop_windows: tuple[tuple[int, int], ...] = ((10, 50),),
) -> dict[str, float]:
    data = pytesseract.image_to_data(
        image, lang="eng", config="--oem 1 --psm 11",
        output_type=pytesseract.Output.DICT
    )
    words = []

    for index, text in enumerate(data["text"]):
        text = text.strip()
        if text and float(data["conf"][index]) > 20:
            words.append({
                "text": text,
                "left": int(data["left"][index]),
                "top": int(data["top"][index]),
                "block_num": int(data["block_num"][index]),
                "par_num": int(data["par_num"][index]),
                "line_num": int(data["line_num"][index]),
            })

    value_headers = [
        word for word in words if word["text"].lower() == "value"
    ]
    if not value_headers:
        return {}

    value_header = min(value_headers, key=lambda word: word["top"])
    label_lines = {}
    for word in words:
        if word["left"] < value_header["left"]:
            line_id = (
                word["block_num"],
                word["par_num"],
                word["line_num"],
            )
            label_lines.setdefault(line_id, []).append(word)

    measurements = {}
    for line_words in label_lines.values():
        label = " ".join(
            word["text"].lower()
            for word in sorted(line_words, key=lambda word: word["left"])
        )
        field = _MEASUREMENT_FIELDS.get(label)
        if not field or field in measurements:
            continue

        row_top = min(word["top"] for word in line_words)
        left = max(0, value_header["left"] - 52)
        for top_margin, bottom_margin in crop_windows:
            cell = image[
                max(0, row_top - top_margin):row_top + bottom_margin,
                left:left + 200
            ]
            if cell.size == 0:
                continue

            cell = cv2.threshold(
                cell, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
            )[1]
            cell = cv2.resize(
                cell, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC
            )
            value = pytesseract.image_to_string(
                cell,
                config=(
                    "--oem 1 --psm 7 "
                    "-c tessedit_char_whitelist=0123456789."
                )
            ).strip()
            if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
                measurements[field] = float(value)
                break

    return measurements
