import re
from dataclasses import dataclass
from typing import Any

from app.schemas.techpack_measurement import (
    MeasurementExtractionIssue,
    MeasurementObservation,
    MeasurementSource,
    MeasurementTolerance,
    SizeMeasurement,
    TechPackMeasurement,
    TechPackMeasurementExtraction,
)


_SIZE_PATTERN = re.compile(
    r"^(?:XXS|2XS|XS|S|M|L|XL|XXL|2XL|XXXL|3XL|OS|ONESIZE|(?:EU|US)?\s*\d{1,3})$",
    re.IGNORECASE,
)
_NUMBER_PATTERN = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_UNIT_PATTERN = re.compile(
    r"\b(?:centimeters?|cm|inches?|inch|in)\b|[\"″]",
    re.IGNORECASE,
)
_POM_CODE_PATTERN = re.compile(
    r"^(?:[A-Z]{1,2}\d{1,3}[A-Z]?|[A-Z]|A[lI])$",
    re.IGNORECASE,
)
_MISSING_VALUES = {"", "-", "–", "—", "n/a", "na", "null", "none", "."}
_MEASUREMENT_LABELS = {
    "neck",
    "chest",
    "chest width",
    "waist",
    "hip",
    "hips",
    "shoulder",
    "shoulder width",
    "sleeve",
    "sleeve length",
    "bicep",
    "biceps",
    "wrist",
    "shirt length",
    "armhole depth",
    "front length",
    "back length",
    "inseam",
    "outseam",
    "body length",
    "across chest",
    "across shoulder",
    "neck circumference",
    "waist circumference",
    "hip circumference",
}


@dataclass(frozen=True)
class _HeaderLayout:
    pom_index: int
    description_index: int | None
    size_columns: tuple[tuple[int, str, str | None], ...]
    value_index: int | None
    unit_index: int | None
    tolerance_index: int | None
    method_index: int | None
    whitespace_delimited: bool = False


def _normalize_header(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", value.lower())).strip()


def _normalize_pom(value: str | None) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "", (value or "").lower())
    if re.fullmatch(r"[a-z]{1,2}l", normalized):
        return normalized[:-1] + "1"
    return normalized


def _unit_from_text(value: str) -> str | None:
    normalized = value.strip().lower()
    if normalized in {"cm", "centimeter", "centimeters"}:
        return "cm"
    if normalized in {"in", "inch", "inches", '"', "″"}:
        return "in"

    match = re.search(r"\b(cm|centimeters?|inches?|inch|in)\b|[\"″]", value, re.I)
    if not match:
        return None
    token = match.group(0).lower()
    return "cm" if token.startswith("cm") or token.startswith("centimeter") else "in"


def _context_unit(text: str) -> str | None:
    matches = re.findall(
        r"(?:units?\s*[:=]\s*|measurements?\s+(?:are\s+)?in\s+)"
        r"(cm|centimeters?|inches?|inch|in)\b",
        text,
        re.IGNORECASE,
    )
    units = {_unit_from_text(match) for match in matches}
    units.discard(None)
    return next(iter(units)) if len(units) == 1 else None


def _parse_value(raw_value: str, default_unit: str | None) -> SizeMeasurement:
    value_text = raw_value.strip()
    if value_text.lower() in _MISSING_VALUES:
        return SizeMeasurement(
            value=None,
            unit=default_unit,
            raw_value=value_text or None,
        )

    unit = _unit_from_text(value_text) or default_unit
    numeric_text = _UNIT_PATTERN.sub("", value_text).strip()
    if _NUMBER_PATTERN.fullmatch(numeric_text):
        return SizeMeasurement(
            value=float(numeric_text),
            unit=unit,
            raw_value=value_text,
        )

    return SizeMeasurement(
        value=None,
        unit=unit,
        raw_value=value_text,
        needs_review=True,
    )


def _parse_tolerance(
    raw_tolerance: str,
    default_unit: str | None,
) -> MeasurementTolerance | None:
    raw = raw_tolerance.strip()
    if not raw:
        return None

    unit = _unit_from_text(raw) or default_unit
    asymmetric = re.search(
        r"\+\s*(\d+(?:\.\d+)?)\s*/\s*-\s*(\d+(?:\.\d+)?)",
        raw,
    )
    if asymmetric:
        return MeasurementTolerance(
            plus=float(asymmetric.group(1)),
            minus=float(asymmetric.group(2)),
            unit=unit,
            raw=raw,
        )

    symmetric = re.search(
        r"(?:\+/-|±)\s*(\d+(?:\.\d+)?)",
        raw,
    )
    if symmetric:
        value = float(symmetric.group(1))
        return MeasurementTolerance(
            plus=value,
            minus=value,
            unit=unit,
            raw=raw,
        )

    return MeasurementTolerance(raw=raw, unit=unit)


def _detect_layout(
    cells: list[str],
    whitespace_delimited: bool = False,
) -> _HeaderLayout | None:
    if whitespace_delimited and len(cells) == 1:
        cells = cells[0].split()

    pom_index = None
    description_index = None
    value_index = None
    unit_index = None
    tolerance_index = None
    method_index = None
    size_columns = []

    for index, cell in enumerate(cells):
        normalized = _normalize_header(cell)
        if normalized in {
            "pom",
            "point of measure",
            "point of measurement",
            "measurement",
            "measurement name",
        }:
            pom_index = index
        elif normalized in {"description", "measurement description", "details"}:
            description_index = index
        elif normalized in {"value", "measurement value", "actual"}:
            value_index = index
        elif normalized in {"unit", "units"}:
            unit_index = index
        elif (
            normalized.startswith("tolerance")
            or normalized == "tol"
            or cell.strip() in {"±", "+/-"}
        ):
            tolerance_index = index
        elif normalized in {
            "method",
            "measurement method",
            "how to measure",
            "measuring instructions",
        }:
            method_index = index

        size_header = re.sub(r"\([^)]*\)", "", cell).strip()
        if _SIZE_PATTERN.fullmatch(size_header):
            size_columns.append((index, size_header.upper(), _unit_from_text(cell)))

    if pom_index is None or (not size_columns and value_index is None):
        return None

    return _HeaderLayout(
        pom_index=pom_index,
        description_index=description_index,
        size_columns=tuple(size_columns),
        value_index=value_index,
        unit_index=unit_index,
        tolerance_index=tolerance_index,
        method_index=method_index,
        whitespace_delimited=whitespace_delimited,
    )


def _split_text_row(line: str) -> tuple[list[str], bool]:
    if "|" in line:
        return [cell.strip() for cell in line.split("|")], False
    if "\t" in line:
        return [cell.strip() for cell in line.split("\t")], False
    if re.search(r"\s{2,}", line):
        return [cell.strip() for cell in re.split(r"\s{2,}", line.strip())], False
    return [line.strip()], True


def _expand_whitespace_row(
    cells: list[str],
    layout: _HeaderLayout,
) -> list[str]:
    if not layout.whitespace_delimited or len(cells) != 1:
        return cells

    tokens = cells[0].split()
    if not tokens:
        return []

    value_count = len(layout.size_columns) or 1
    if len(tokens) < value_count + 1:
        return tokens

    indices = [
        layout.pom_index,
        layout.description_index,
        layout.value_index,
        layout.unit_index,
        layout.tolerance_index,
        layout.method_index,
        *(index for index, _, _ in layout.size_columns),
    ]
    result = [""] * (max(index for index in indices if index is not None) + 1)
    result[layout.pom_index] = tokens[0]

    values = tokens[-value_count:]
    value_start = len(tokens) - value_count
    if layout.description_index is not None and value_start > 1:
        result[layout.description_index] = " ".join(tokens[1:value_start])

    if layout.size_columns:
        for (index, _, _), value in zip(layout.size_columns, values):
            result[index] = value
    elif layout.value_index is not None:
        result[layout.value_index] = values[0]

    return result


def _cell(cells: list[str], index: int | None) -> str:
    if index is None or index >= len(cells):
        return ""
    return cells[index].strip()


def _source(
    unit: dict[str, Any],
    table_index: int,
    row_number: int,
) -> MeasurementSource:
    return MeasurementSource(
        unit_type=unit.get("unit_type", "image"),
        page_number=unit.get("page_number"),
        worksheet_name=unit.get("worksheet_name"),
        filename=unit.get("filename"),
        table_index=table_index,
        row_number=row_number,
    )


def _row_observation(
    cells: list[str],
    layout: _HeaderLayout,
    unit: dict[str, Any],
    table_index: int,
    row_number: int,
    default_unit: str | None,
) -> tuple[str | None, MeasurementObservation] | None:
    cells = _expand_whitespace_row(cells, layout)
    pom = _cell(cells, layout.pom_index) or None
    description = _cell(cells, layout.description_index) or None
    row_unit = _unit_from_text(_cell(cells, layout.unit_index)) or default_unit
    size_values = []

    if layout.size_columns:
        for index, size, header_unit in layout.size_columns:
            size_values.append(
                _parse_value(
                    _cell(cells, index),
                    _unit_from_text(_cell(cells, index))
                    or header_unit
                    or row_unit,
                ).model_copy(update={"size": size})
            )
    elif layout.value_index is not None:
        size_values.append(
            _parse_value(_cell(cells, layout.value_index), row_unit)
        )
    else:
        return None

    tolerance = _parse_tolerance(
        _cell(cells, layout.tolerance_index),
        row_unit,
    )
    method = _cell(cells, layout.method_index) or None

    if not pom and not description and not any(
        value.raw_value is not None for value in size_values
    ):
        return None

    return pom, MeasurementObservation(
        description=description,
        size_values=size_values,
        tolerance=tolerance,
        measurement_method=method,
        source=_source(unit, table_index, row_number),
    )


def _inline_observation(
    cells: list[str],
    unit: dict[str, Any],
    row_number: int,
    default_unit: str | None,
) -> tuple[str, MeasurementObservation] | None:
    if len(cells) == 1:
        match = re.match(r"^\s*([^:=|]{2,60})\s*[:=]\s*(.*?)\s*$", cells[0])
        if not match:
            return None
        label, raw_value = match.groups()
    elif len(cells) == 2:
        label, raw_value = cells
    else:
        return None

    pom = label.strip()
    if _normalize_header(pom) not in _MEASUREMENT_LABELS:
        return None

    return pom, MeasurementObservation(
        description=None,
        size_values=[_parse_value(raw_value, default_unit)],
        tolerance=None,
        measurement_method=None,
        source=_source(unit, 0, row_number),
    )


def _row_text(row: list[str]) -> str:
    return " ".join(cell.strip() for cell in row if cell.strip()).strip()


def _vertical_value_tokens(row: list[str]) -> list[str]:
    tokens = []
    for cell in row:
        parts = cell.strip().split()
        for part in parts:
            if (
                tokens
                and part.lower() in {"cm", "in", "inch", "inches"}
                and _NUMBER_PATTERN.fullmatch(tokens[-1])
            ):
                tokens[-1] += f" {part}"
            else:
                tokens.append(part)
    return tokens


def _vertical_size_header(
    rows: list[tuple[int, list[str]]],
    start_index: int,
) -> tuple[list[str], int, bool] | None:
    sizes = []
    cursor = start_index
    while cursor < len(rows):
        _, cells = rows[cursor]
        if len(cells) != 1 or not _SIZE_PATTERN.fullmatch(cells[0].strip()):
            break
        sizes.append(cells[0].strip().upper())
        cursor += 1

    tolerance_column = (
        cursor < len(rows)
        and _normalize_header(_row_text(rows[cursor][1])) in {"tol", "tolerance"}
    )
    size_marker = any(
        _normalize_header(_row_text(rows[index][1])) in {"size", "size chart", "grading"}
        for index in range(max(0, start_index - 10), start_index)
    )
    if len(sizes) < 3 or not (tolerance_column or size_marker):
        return None
    return sizes, cursor + int(tolerance_column), tolerance_column


def _extract_vertical_tables(
    rows: list[tuple[int, list[str]]],
    unit: dict[str, Any],
    default_unit: str | None,
    first_table_index: int,
) -> tuple[list[tuple[str | None, MeasurementObservation]], set[int], int]:
    parsed = []
    consumed_rows = set()
    table_count = 0
    cursor = 0

    while cursor < len(rows):
        header = _vertical_size_header(rows, cursor)
        if not header:
            cursor += 1
            continue

        sizes, data_start, has_tolerance = header
        table_count += 1
        table_index = first_table_index + table_count
        for header_row in rows[cursor:data_start]:
            consumed_rows.add(header_row[0])
        cursor = data_start

        while cursor < len(rows):
            if _vertical_size_header(rows, cursor):
                break

            row_number, cells = rows[cursor]
            code = _row_text(cells)
            if not _POM_CODE_PATTERN.fullmatch(code):
                cursor += 1
                continue

            consumed_rows.add(row_number)
            pom = code
            cursor += 1
            description = None
            if cursor < len(rows):
                possible_description = _row_text(rows[cursor][1])
                if (
                    possible_description
                    and not _POM_CODE_PATTERN.fullmatch(possible_description)
                    and not _NUMBER_PATTERN.fullmatch(possible_description)
                    and not _vertical_size_header(rows, cursor)
                ):
                    description = possible_description
                    consumed_rows.add(rows[cursor][0])
                    cursor += 1

            size_values = []
            while cursor < len(rows) and len(size_values) < len(sizes):
                value_row_number, value_cells = rows[cursor]
                value_text = _row_text(value_cells)
                if (
                    _POM_CODE_PATTERN.fullmatch(value_text)
                    or _normalize_header(value_text) in {"tol", "tolerance"}
                    or _vertical_size_header(rows, cursor)
                ):
                    break

                tokens = _vertical_value_tokens(value_cells)
                if not tokens:
                    cursor += 1
                    continue
                for token in tokens:
                    if len(size_values) >= len(sizes):
                        break
                    value = _parse_value(token, default_unit)
                    size_values.append(value.model_copy(
                        update={"size": sizes[len(size_values)]}
                    ))
                consumed_rows.add(value_row_number)
                cursor += 1

            while len(size_values) < len(sizes):
                size_values.append(
                    SizeMeasurement(
                        size=sizes[len(size_values)],
                        value=None,
                        unit=default_unit,
                    )
                )

            meaningful_description = bool(
                re.search(r"[a-z]{3,}", description or "", re.IGNORECASE)
            )
            readable_value_count = sum(
                value.value is not None for value in size_values
            )
            if (
                not meaningful_description
                and readable_value_count < (len(sizes) + 1) // 2
            ):
                continue

            tolerance = None
            if has_tolerance and cursor < len(rows):
                tolerance_text = _row_text(rows[cursor][1])
                if (
                    tolerance_text
                    and not _POM_CODE_PATTERN.fullmatch(tolerance_text)
                    and not _vertical_size_header(rows, cursor)
                ):
                    tolerance = _parse_tolerance(tolerance_text, default_unit)
                    consumed_rows.add(rows[cursor][0])
                    cursor += 1

            parsed.append((
                pom,
                MeasurementObservation(
                    description=description,
                    size_values=size_values,
                    tolerance=tolerance,
                    measurement_method=None,
                    source=_source(unit, table_index, row_number),
                ),
            ))

    return parsed, consumed_rows, table_count


def _unit_rows(unit: dict[str, Any]) -> list[tuple[int, list[str]]]:
    table_rows = unit.get("table_rows")
    if isinstance(table_rows, list):
        result = []
        for row in table_rows:
            if isinstance(row, dict):
                row_number = row.get("row_number")
                cells = row.get("cells")
            else:
                row_number = None
                cells = row
            if isinstance(cells, (list, tuple)):
                result.append(
                    (
                        int(row_number) if row_number is not None else len(result) + 1,
                        ["" if value is None else str(value).strip() for value in cells],
                    )
                )
        return result

    text = unit.get("extracted_text", "")
    return [
        (_line_number, _split_text_row(line)[0])
        for _line_number, line in enumerate(text.splitlines(), start=1)
        if line.strip()
        and not re.match(r"^\s*(?:Page\s+\d+|Sheet:)", line, re.IGNORECASE)
    ]


def _source_key(source: MeasurementSource) -> tuple[Any, ...]:
    return (
        source.unit_type,
        source.page_number,
        source.worksheet_name,
        source.filename,
        source.table_index,
        source.row_number,
    )


def _unique_sources(sources: list[MeasurementSource]) -> list[MeasurementSource]:
    unique = {}
    for source in sources:
        unique.setdefault(_source_key(source), source)
    return list(unique.values())


def _aggregate(
    parsed: list[tuple[str | None, MeasurementObservation]],
    units_processed: int,
) -> TechPackMeasurementExtraction:
    groups: dict[tuple[str, ...], dict[str, Any]] = {}
    for index, (pom, observation) in enumerate(parsed):
        normalized = _normalize_pom(pom)
        key = ("pom", normalized) if normalized else (
            "source",
            str(_source_key(observation.source)),
            str(index),
        )
        group = groups.setdefault(
            key,
            {"pom": pom, "observations": []},
        )
        group["observations"].append(observation)

    measurements = []
    issues = []
    for group in groups.values():
        observations = group["observations"]
        flags = set()
        sources = _unique_sources([item.source for item in observations])

        if len(observations) > 1:
            flags.add("duplicate_pom")
            issues.append(
                MeasurementExtractionIssue(
                    code="duplicate_pom",
                    pom=group["pom"],
                    message="Point of measurement appears in multiple rows or tables.",
                    sources=sources,
                )
            )

        missing_sources = []
        unreadable_sources = []
        values_by_size: dict[
            tuple[str | None, str | None], list[tuple[float, MeasurementSource]]
        ] = {}
        for observation in observations:
            for value in observation.size_values:
                if value.value is None:
                    if value.needs_review:
                        flags.add("unreadable_value")
                        unreadable_sources.append(observation.source)
                    else:
                        flags.add("missing_value")
                        missing_sources.append(observation.source)
                else:
                    key = (
                        value.size.upper() if value.size is not None else None,
                        value.unit,
                    )
                    values_by_size.setdefault(key, []).append(
                        (value.value, observation.source)
                    )

        for size_values in values_by_size.values():
            unique_values = {value for value, _ in size_values}
            if len(unique_values) > 1:
                flags.add("conflicting_values")
                issues.append(
                    MeasurementExtractionIssue(
                        code="conflicting_values",
                        pom=group["pom"],
                        message=(
                            "Conflicting values were retained; no value was "
                            "selected."
                        ),
                        sources=_unique_sources(
                            [source for _, source in size_values]
                        ),
                    )
                )

        if missing_sources:
            issues.append(
                MeasurementExtractionIssue(
                    code="missing_value",
                    pom=group["pom"],
                    message="One or more size values are missing.",
                    sources=_unique_sources(missing_sources),
                )
            )
        if unreadable_sources:
            issues.append(
                MeasurementExtractionIssue(
                    code="unreadable_value",
                    pom=group["pom"],
                    message="One or more values could not be read and need review.",
                    sources=_unique_sources(unreadable_sources),
                )
            )

        measurements.append(
            TechPackMeasurement(
                pom=group["pom"],
                observations=observations,
                flags=sorted(flags),
            )
        )

    return TechPackMeasurementExtraction(
        measurements=measurements,
        issues=issues,
        source_units_processed=units_processed,
    )


def extract_techpack_measurements(
    classified_units: list[dict[str, Any]],
) -> TechPackMeasurementExtraction:
    """Extract tabular measurements from already-extracted classified units."""
    parsed = []
    previous_page_layout = None
    previous_page_table_index = 1

    for unit in classified_units:
        unit_type = unit.get("unit_type", "image")
        rows = _unit_rows(unit)
        default_unit = _context_unit(unit.get("extracted_text", ""))
        active_layout = (
            previous_page_layout if unit_type == "page" else None
        )
        table_index = previous_page_table_index if active_layout else 0
        vertical_parsed, vertical_rows, vertical_table_count = (
            _extract_vertical_tables(
                rows,
                unit,
                default_unit,
                table_index,
            )
        )
        parsed.extend(vertical_parsed)
        table_index += vertical_table_count

        for row_number, row in rows:
            if row_number in vertical_rows:
                continue
            if not any(cell.strip() for cell in row):
                continue

            if len(row) == 1:
                inline = _inline_observation(
                    row,
                    unit,
                    row_number,
                    default_unit,
                )
                if inline:
                    parsed.append(inline)
                    continue

            whitespace_delimited = len(row) == 1
            layout = _detect_layout(row, whitespace_delimited)
            if layout:
                active_layout = layout
                table_index += 1
                continue

            if active_layout is not None:
                observation = _row_observation(
                    row,
                    active_layout,
                    unit,
                    table_index or 1,
                    row_number,
                    default_unit,
                )
                if observation:
                    parsed.append(observation)
                    continue

            inline = _inline_observation(
                row,
                unit,
                row_number,
                default_unit,
            )
            if inline:
                parsed.append(inline)

        if unit_type == "page":
            previous_page_layout = active_layout
            previous_page_table_index = table_index or 1
        else:
            previous_page_layout = None
            previous_page_table_index = 1

    return _aggregate(parsed, len(classified_units))
