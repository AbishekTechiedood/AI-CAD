from __future__ import annotations

from datetime import datetime, timezone
from io import StringIO
import math
from typing import Iterable
from uuid import uuid4

import ezdxf
from shapely.geometry import LineString, Point, Polygon

from app.schemas.pattern import (
    PatternGeometry,
    PatternPiece,
    PatternSegment,
    Point2D,
)
from app.schemas.pattern_workflow import (
    PatternValidationIssue,
    PatternValidationReport,
)


_MM_PER_UNIT = {"mm": 1.0, "cm": 10.0, "in": 25.4}
_DXF_LAYERS = {
    "CUT",
    "STITCHING",
    "NOTCHES",
    "GRAINLINE",
    "FOLD",
    "DRILL_HOLES",
    "LABELS",
    "ANNOTATIONS",
}
_TOLERANCE_MM = 0.01


def _distance(left: Point2D, right: Point2D) -> float:
    return math.hypot(left.x - right.x, left.y - right.y)


def _segment_points(segment: PatternSegment, steps: int = 32) -> list[Point2D]:
    if segment.kind == "line":
        return [segment.start, segment.end]
    control1 = segment.control1
    control2 = segment.control2
    if control1 is None or control2 is None:
        return [segment.start, segment.end]
    points = []
    for index in range(steps + 1):
        t = index / steps
        one_minus_t = 1 - t
        points.append(Point2D(
            x=(
                one_minus_t**3 * segment.start.x
                + 3 * one_minus_t**2 * t * control1.x
                + 3 * one_minus_t * t**2 * control2.x
                + t**3 * segment.end.x
            ),
            y=(
                one_minus_t**3 * segment.start.y
                + 3 * one_minus_t**2 * t * control1.y
                + 3 * one_minus_t * t**2 * control2.y
                + t**3 * segment.end.y
            ),
        ))
    return points


def _sample_path(piece: PatternPiece) -> list[Point2D]:
    points: list[Point2D] = []
    for segment in piece.stitching_line.segments:
        sampled = _segment_points(segment)
        points.extend(sampled if not points else sampled[1:])
    return points


def _curve_length(segment: PatternSegment) -> float:
    points = _segment_points(segment)
    return sum(_distance(left, right) for left, right in zip(points, points[1:]))


def _finite_points(points: Iterable[Point2D]) -> bool:
    return all(math.isfinite(point.x) and math.isfinite(point.y) for point in points)


def _piece_points(piece: PatternPiece) -> Iterable[Point2D]:
    for segment in piece.stitching_line.segments:
        yield segment.start
        yield segment.end
        if segment.control1 is not None:
            yield segment.control1
        if segment.control2 is not None:
            yield segment.control2
    yield from piece.cutting_outline
    yield piece.grainline.start
    yield piece.grainline.end
    if piece.fold_line is not None:
        yield piece.fold_line.start
        yield piece.fold_line.end
    for notch in piece.notches:
        yield notch.point
        yield notch.direction
    for hole in piece.drill_holes:
        yield hole.center
    for dart in piece.darts:
        yield dart.apex
        yield dart.leg_start
        yield dart.leg_end
    for annotation in piece.annotations:
        yield annotation.start
        yield annotation.end


def _add_issue(
    issues: list[PatternValidationIssue],
    *,
    category: str,
    code: str,
    severity: str,
    message: str,
    piece_id: str | None = None,
) -> None:
    key = (category, code, piece_id)
    if any((item.category, item.code, item.piece_id) == key for item in issues):
        return
    issues.append(PatternValidationIssue(
        category=category,
        code=code,
        severity=severity,
        piece_id=piece_id,
        message=message,
    ))


def _validate_measurements(
    pattern: PatternGeometry,
    issues: list[PatternValidationIssue],
) -> None:
    measurements = pattern.measurement_inputs
    by_dimension = {item.dimension: item.value_mm for item in measurements}
    expected = {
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
    }
    missing = expected - by_dimension.keys()
    extra_or_duplicate = (
        len(measurements) != len(expected) or by_dimension.keys() != expected
    )
    if missing or extra_or_duplicate:
        _add_issue(
            issues,
            category="measurement",
            code="measurement_set_incomplete",
            severity="error",
            message=(
                "The approved measurement inputs must contain exactly one "
                "value for each required T-shirt dimension."
            ),
        )
        return

    values = by_dimension
    invalid_values = [
        item.dimension
        for item in measurements
        if not math.isfinite(item.value_mm) or item.value_mm <= 0
    ]
    if invalid_values:
        _add_issue(
            issues,
            category="measurement",
            code="invalid_measurement_value",
            severity="error",
            message="Measurement values must be finite positive millimeters.",
        )
        return
    consistency_checks = [
        (
            values["half_chest"] > values["shoulder_width"] / 2,
            "Half chest must exceed half the shoulder width.",
        ),
        (
            values["shoulder_width"] / 2 > values["neck_width"] / 2,
            "Half shoulder width must exceed half the neck width.",
        ),
        (
            values["armhole_depth"]
            < values["body_length"]
            - max(values["front_neck_depth"], values["back_neck_depth"]),
            "Armhole depth must be less than the usable body length.",
        ),
        (
            values["bicep_half_width"]
            >= values["sleeve_opening_half_width"],
            "Sleeve opening half-width cannot exceed bicep half-width.",
        ),
    ]
    for is_consistent, message in consistency_checks:
        if not is_consistent:
            _add_issue(
                issues,
                category="measurement",
                code="measurement_inconsistency",
                severity="error",
                message=message,
            )


def _validate_piece_geometry(
    pattern: PatternGeometry,
    issues: list[PatternValidationIssue],
) -> None:
    piece_ids = [piece.label.piece_id for piece in pattern.pieces]
    if len(piece_ids) != len(set(piece_ids)):
        _add_issue(
            issues,
            category="integrity",
            code="duplicate_piece_id",
            severity="error",
            message="Pattern piece identifiers must be unique.",
        )

    for piece in pattern.pieces:
        piece_id = piece.label.piece_id
        if not piece.label.piece_name.strip() or piece.label.size != pattern.size:
            _add_issue(
                issues,
                category="integrity",
                code="invalid_piece_label",
                severity="error",
                piece_id=piece_id,
                message="Each piece needs a name and a label matching the pattern size.",
            )
        if not _finite_points(_piece_points(piece)):
            _add_issue(
                issues,
                category="geometry",
                code="non_finite_coordinate",
                severity="error",
                piece_id=piece_id,
                message="Pattern coordinates must all be finite.",
            )
            continue

        segments = piece.stitching_line.segments
        continuity_errors = any(
            _distance(left.end, right.start) > _TOLERANCE_MM
            for left, right in zip(segments, segments[1:])
        )
        if piece.stitching_line.closed:
            continuity_errors = continuity_errors or (
                _distance(segments[-1].end, segments[0].start)
                > _TOLERANCE_MM
            )
        else:
            _add_issue(
                issues,
                category="geometry",
                code="open_stitching_path",
                severity="error",
                piece_id=piece_id,
                message="The stitching path must be marked closed.",
            )
        if continuity_errors:
            _add_issue(
                issues,
                category="geometry",
                code="disconnected_stitching_path",
                severity="error",
                piece_id=piece_id,
                message="Adjacent stitching segments must meet and close.",
            )

        sampled_stitch = _sample_path(piece)
        stitch_line = LineString([(point.x, point.y) for point in sampled_stitch])
        stitch_polygon = Polygon([(point.x, point.y) for point in sampled_stitch])
        cut_polygon = Polygon(
            [(point.x, point.y) for point in piece.cutting_outline]
        )
        if not stitch_line.is_simple or not stitch_polygon.is_valid:
            _add_issue(
                issues,
                category="geometry",
                code="self_intersecting_stitching_outline",
                severity="error",
                piece_id=piece_id,
                message="The sampled stitching contour must not self-intersect.",
            )
        if stitch_polygon.area <= 0:
            _add_issue(
                issues,
                category="geometry",
                code="zero_area_stitching_outline",
                severity="error",
                piece_id=piece_id,
                message="The stitching contour must enclose a positive area.",
            )
        if not cut_polygon.is_valid or cut_polygon.area <= 0:
            _add_issue(
                issues,
                category="geometry",
                code="invalid_cutting_outline",
                severity="error",
                piece_id=piece_id,
                message="The cutting contour must be a valid polygon with positive area.",
            )

        piece_polygon = cut_polygon.buffer(_TOLERANCE_MM)
        grainline = LineString([
            (piece.grainline.start.x, piece.grainline.start.y),
            (piece.grainline.end.x, piece.grainline.end.y),
        ])
        if grainline.length <= _TOLERANCE_MM or not all(
            piece_polygon.covers(Point(point.x, point.y))
            for point in (piece.grainline.start, piece.grainline.end)
        ):
            _add_issue(
                issues,
                category="integrity",
                code="invalid_grainline",
                severity="error",
                piece_id=piece_id,
                message="The grainline must be nonzero and lie within the cutting piece.",
            )

        for notch in piece.notches:
            direction_length = math.hypot(notch.direction.x, notch.direction.y)
            if (
                abs(direction_length - 1.0) > 0.01
                or stitch_line.distance(Point(notch.point.x, notch.point.y)) > 0.5
            ):
                _add_issue(
                    issues,
                    category="integrity",
                    code="invalid_notch",
                    severity="error",
                    piece_id=piece_id,
                    message=(
                        f"Notch {notch.name!r} must have a unit direction and "
                        "be positioned on the stitching contour."
                    ),
                )
        for hole in piece.drill_holes:
            if not piece_polygon.covers(Point(hole.center.x, hole.center.y)):
                _add_issue(
                    issues,
                    category="integrity",
                    code="drill_hole_outside_piece",
                    severity="error",
                    piece_id=piece_id,
                    message=f"Drill hole {hole.name!r} lies outside the cutting piece.",
                )
        for seam_type, allowance in piece.seam_allowances_mm.items():
            if not math.isfinite(allowance) or allowance < 0:
                _add_issue(
                    issues,
                    category="seam",
                    code="invalid_seam_allowance",
                    severity="error",
                    piece_id=piece_id,
                    message=f"Seam allowance {seam_type!r} must be finite and nonnegative.",
                )
        for segment in segments:
            if segment.seam_type not in piece.seam_allowances_mm:
                _add_issue(
                    issues,
                    category="seam",
                    code="missing_seam_allowance",
                    severity="error",
                    piece_id=piece_id,
                    message=(
                        f"No seam allowance is configured for "
                        f"{segment.seam_type!r}."
                    ),
                )
        if piece.seam_allowances_mm.get("fold", 0.0) != 0:
            _add_issue(
                issues,
                category="seam",
                code="fold_allowance_nonzero",
                severity="error",
                piece_id=piece_id,
                message="Fold lines must have zero seam allowance.",
            )


def _validate_seam_lengths(
    pattern: PatternGeometry,
    issues: list[PatternValidationIssue],
) -> None:
    if pattern.construction is None:
        _add_issue(
            issues,
            category="seam",
            code="construction_settings_missing",
            severity="warning",
            message=(
                "Stored geometry has no construction snapshot; seam-length "
                "compatibility cannot be independently rechecked."
            ),
        )
        return
    lengths: dict[str, float] = {}
    for piece in pattern.pieces:
        for segment in piece.stitching_line.segments:
            if segment.name in {
                "front_armhole",
                "back_armhole",
                "sleeve_cap_front",
                "sleeve_cap_back",
            }:
                lengths[segment.name] = _curve_length(segment)
    required = {
        "front_armhole",
        "back_armhole",
        "sleeve_cap_front",
        "sleeve_cap_back",
    }
    if not required.issubset(lengths):
        _add_issue(
            issues,
            category="seam",
            code="seam_segments_missing",
            severity="error",
            message="Required armhole or sleeve-cap seam segments are missing.",
        )
        return
    construction = pattern.construction
    multiplier = _MM_PER_UNIT[construction.unit]
    armholes = lengths["front_armhole"] + lengths["back_armhole"]
    sleeve_cap = lengths["sleeve_cap_front"] + lengths["sleeve_cap_back"]
    expected = armholes + construction.sleeve_cap_ease * multiplier
    tolerance = construction.seam_match_tolerance * multiplier
    if abs(sleeve_cap - expected) > tolerance:
        _add_issue(
            issues,
            category="seam",
            code="seam_length_mismatch",
            severity="warning",
            piece_id="sleeve",
            message=(
                f"Sleeve cap length {sleeve_cap:.1f} mm does not match "
                f"armholes plus configured ease ({expected:.1f} mm) within "
                f"{tolerance:.1f} mm."
            ),
        )


def _same_point(actual, expected: Point2D) -> bool:
    return (
        abs(actual[0] - expected.x) <= _TOLERANCE_MM
        and abs(actual[1] - expected.y) <= _TOLERANCE_MM
    )


def _validate_dxf(
    pattern: PatternGeometry,
    dxf_content: str,
    issues: list[PatternValidationIssue],
) -> None:
    try:
        drawing = ezdxf.read(StringIO(dxf_content))
        audit = drawing.audit()
    except (ezdxf.DXFError, ValueError):
        _add_issue(
            issues,
            category="dxf",
            code="dxf_unreadable",
            severity="error",
            message="The exported DXF could not be re-imported.",
        )
        return
    if audit.errors:
        _add_issue(
            issues,
            category="dxf",
            code="dxf_audit_errors",
            severity="error",
            message=f"DXF audit found {len(audit.errors)} structural error(s).",
        )
    if drawing.header.get("$INSUNITS") != ezdxf.units.MM:
        _add_issue(
            issues,
            category="dxf",
            code="dxf_units_mismatch",
            severity="error",
            message="DXF insertion units must be millimeters.",
        )
    missing_layers = {
        layer for layer in _DXF_LAYERS
        if not drawing.layers.has_entry(layer)
    }
    if missing_layers:
        _add_issue(
            issues,
            category="dxf",
            code="dxf_layers_missing",
            severity="error",
            message="DXF is missing required layers: " + ", ".join(sorted(missing_layers)),
        )

    modelspace = drawing.modelspace()
    cut_layer_entities = [
        entity for entity in modelspace
        if entity.dxf.layer == "CUT"
    ]
    cut_entities = [
        entity for entity in cut_layer_entities
        if entity.dxftype() == "LWPOLYLINE"
    ]
    if (
        len(cut_layer_entities) != len(pattern.pieces)
        or len(cut_entities) != len(pattern.pieces)
    ):
        _add_issue(
            issues,
            category="dxf",
            code="dxf_cut_piece_count_mismatch",
            severity="error",
            message="DXF cutting-outline count does not match the pattern pieces.",
        )
    else:
        for entity, piece in zip(cut_entities, pattern.pieces):
            actual_points = list(entity.get_points("xy"))
            expected_points = piece.cutting_outline
            if (
                not entity.closed
                or len(actual_points) != len(expected_points)
                or any(
                    not _same_point(actual, expected)
                    for actual, expected in zip(actual_points, expected_points)
                )
            ):
                _add_issue(
                    issues,
                    category="dxf",
                    code="dxf_cut_geometry_mismatch",
                    severity="error",
                    piece_id=piece.label.piece_id,
                    message=(
                        "DXF cutting coordinates do not match the stored "
                        "pattern geometry within 0.01 mm."
                    ),
                )

    actual_stitching = [
        entity for entity in modelspace
        if entity.dxf.layer == "STITCHING"
    ]
    expected_lines: list[tuple[Point2D, Point2D]] = []
    expected_splines: list[list[Point2D]] = []
    for piece in pattern.pieces:
        for segment in piece.stitching_line.segments:
            if segment.kind == "line":
                expected_lines.append((segment.start, segment.end))
            else:
                expected_splines.append([
                    segment.start,
                    segment.control1,
                    segment.control2,
                    segment.end,
                ])
        for dart in piece.darts:
            expected_lines.extend([
                (dart.leg_start, dart.apex),
                (dart.apex, dart.leg_end),
            ])
    actual_lines = [
        entity for entity in actual_stitching
        if entity.dxftype() == "LINE"
    ]
    actual_splines = [
        entity for entity in actual_stitching
        if entity.dxftype() == "SPLINE"
    ]
    if (
        len(actual_lines) != len(expected_lines)
        or len(actual_splines) != len(expected_splines)
        or len(actual_stitching) != len(actual_lines) + len(actual_splines)
    ):
        _add_issue(
            issues,
            category="dxf",
            code="dxf_stitching_entity_count_mismatch",
            severity="error",
            message="DXF stitching entities do not match the stored segments.",
        )
    else:
        for entity, (start, end) in zip(actual_lines, expected_lines):
            if not (
                _same_point(entity.dxf.start, start)
                and _same_point(entity.dxf.end, end)
            ):
                _add_issue(
                    issues,
                    category="dxf",
                    code="dxf_stitching_geometry_mismatch",
                    severity="error",
                    message="DXF line coordinates differ from the stored geometry.",
                )
                break

    def validate_line_layer(
        layer: str,
        expected: list[tuple[Point2D, Point2D]],
        code: str,
        description: str,
    ) -> None:
        entities = [
            entity for entity in modelspace
            if entity.dxf.layer == layer
        ]
        lines = [
            entity for entity in entities
            if entity.dxftype() == "LINE"
        ]
        if len(entities) != len(expected) or len(lines) != len(expected):
            _add_issue(
                issues,
                category="dxf",
                code=code + "_count_mismatch",
                severity="error",
                message=f"DXF {description} entities do not match the pattern.",
            )
            return
        for entity, (start, end) in zip(lines, expected):
            if not (
                _same_point(entity.dxf.start, start)
                and _same_point(entity.dxf.end, end)
            ):
                _add_issue(
                    issues,
                    category="dxf",
                    code=code + "_geometry_mismatch",
                    severity="error",
                    message=f"DXF {description} coordinates differ from the pattern.",
                )
                return

    validate_line_layer(
        "GRAINLINE",
        [
            (piece.grainline.start, piece.grainline.end)
            for piece in pattern.pieces
        ],
        "dxf_grainline",
        "grainline",
    )
    validate_line_layer(
        "FOLD",
        [
            (piece.fold_line.start, piece.fold_line.end)
            for piece in pattern.pieces
            if piece.fold_line is not None
        ],
        "dxf_fold",
        "fold-line",
    )
    notch_lines = []
    for piece in pattern.pieces:
        for notch in piece.notches:
            perpendicular = Point2D(
                x=-notch.direction.y,
                y=notch.direction.x,
            )
            for index in range(notch.count):
                offset = (index - (notch.count - 1) / 2) * 2.5
                center_x = notch.point.x + perpendicular.x * offset
                center_y = notch.point.y + perpendicular.y * offset
                half_depth = notch.depth / 2
                notch_lines.append((
                    Point2D(
                        x=center_x - notch.direction.x * half_depth,
                        y=center_y - notch.direction.y * half_depth,
                    ),
                    Point2D(
                        x=center_x + notch.direction.x * half_depth,
                        y=center_y + notch.direction.y * half_depth,
                    ),
                ))
    validate_line_layer(
        "NOTCHES",
        notch_lines,
        "dxf_notch",
        "notch",
    )

    expected_holes = [
        hole
        for piece in pattern.pieces
        for hole in piece.drill_holes
    ]
    hole_entities = [
        entity for entity in modelspace
        if entity.dxf.layer == "DRILL_HOLES"
    ]
    if (
        len(hole_entities) != len(expected_holes)
        or any(entity.dxftype() != "CIRCLE" for entity in hole_entities)
    ):
        _add_issue(
            issues,
            category="dxf",
            code="dxf_drill_hole_count_mismatch",
            severity="error",
            message="DXF drill-hole entities do not match the pattern.",
        )
    else:
        for entity, hole in zip(hole_entities, expected_holes):
            if (
                not _same_point(entity.dxf.center, hole.center)
                or abs(entity.dxf.radius - hole.radius) > _TOLERANCE_MM
            ):
                _add_issue(
                    issues,
                    category="dxf",
                    code="dxf_drill_hole_geometry_mismatch",
                    severity="error",
                    piece_id=next(
                        piece.label.piece_id
                        for piece in pattern.pieces
                        if hole in piece.drill_holes
                    ),
                    message="DXF drill-hole coordinates differ from the pattern.",
                )
                break

    expected_grain_labels = [
        (
            "GRAINLINE",
            Point2D(
                x=(piece.grainline.start.x + piece.grainline.end.x) / 2,
                y=(piece.grainline.start.y + piece.grainline.end.y) / 2,
            ),
        )
        for piece in pattern.pieces
    ]
    label_entities = [
        entity for entity in modelspace
        if entity.dxf.layer == "LABELS"
    ]
    grain_labels = [
        entity for entity in label_entities
        if entity.dxftype() == "TEXT"
    ]
    piece_labels = [
        entity for entity in label_entities
        if entity.dxftype() == "MTEXT"
    ]
    if (
        len(label_entities) != len(pattern.pieces) * 2
        or len(grain_labels) != len(expected_grain_labels)
        or len(piece_labels) != len(pattern.pieces)
    ):
        _add_issue(
            issues,
            category="dxf",
            code="dxf_label_count_mismatch",
            severity="error",
            message="DXF label entities do not match the pattern pieces.",
        )
    else:
        for entity, (text, point) in zip(grain_labels, expected_grain_labels):
            if (
                entity.dxf.text != text
                or not _same_point(entity.dxf.insert, point)
            ):
                _add_issue(
                    issues,
                    category="dxf",
                    code="dxf_grainline_label_mismatch",
                    severity="error",
                    message="DXF grainline label differs from the pattern.",
                )
                break
        for entity, piece in zip(piece_labels, pattern.pieces):
            expected_text = (
                f"{piece.label.piece_name}\\PSize {piece.label.size}"
                f"\\PCut {piece.label.cut_quantity}"
            )
            xs = [point.x for point in piece.cutting_outline]
            ys = [point.y for point in piece.cutting_outline]
            expected_position = Point2D(
                x=(min(xs) + max(xs)) / 2,
                y=(min(ys) + max(ys)) / 2,
            )
            if (
                entity.text != expected_text
                or not _same_point(entity.dxf.insert, expected_position)
            ):
                _add_issue(
                    issues,
                    category="dxf",
                    code="dxf_piece_label_mismatch",
                    severity="error",
                    piece_id=piece.label.piece_id,
                    message="DXF piece label differs from the pattern.",
                )
                break

    expected_annotations = [
        (annotation, piece.label.piece_id)
        for piece in pattern.pieces
        for annotation in piece.annotations
    ]
    annotation_entities = [
        entity for entity in modelspace
        if entity.dxf.layer == "ANNOTATIONS"
    ]
    annotation_lines = [
        entity for entity in annotation_entities
        if entity.dxftype() == "LINE"
    ]
    annotation_text = [
        entity for entity in annotation_entities
        if entity.dxftype() == "TEXT"
    ]
    if (
        len(annotation_entities) != len(expected_annotations) * 2
        or len(annotation_lines) != len(expected_annotations)
        or len(annotation_text) != len(expected_annotations)
    ):
        _add_issue(
            issues,
            category="dxf",
            code="dxf_annotation_count_mismatch",
            severity="error",
            message="DXF annotation entities do not match the pattern.",
        )
    else:
        for (annotation, piece_id), line, text in zip(
            expected_annotations,
            annotation_lines,
            annotation_text,
        ):
            midpoint = Point2D(
                x=(annotation.start.x + annotation.end.x) / 2,
                y=(annotation.start.y + annotation.end.y) / 2,
            )
            if not (
                _same_point(line.dxf.start, annotation.start)
                and _same_point(line.dxf.end, annotation.end)
                and text.dxf.text == annotation.text
                and _same_point(text.dxf.insert, midpoint)
            ):
                _add_issue(
                    issues,
                    category="dxf",
                    code="dxf_annotation_geometry_mismatch",
                    severity="error",
                    piece_id=piece_id,
                    message="DXF annotation differs from the pattern.",
                )
                break

    for entity, expected_points in zip(actual_splines, expected_splines):
        actual_points = list(entity.control_points)
        if (
            len(actual_points) != len(expected_points)
            or any(
                not _same_point(actual, expected)
                for actual, expected in zip(actual_points, expected_points)
            )
        ):
            _add_issue(
                issues,
                category="dxf",
                code="dxf_spline_geometry_mismatch",
                severity="error",
                message="DXF Bezier control points differ from the stored geometry.",
            )
            break


def validate_pattern_geometry(
    pattern: PatternGeometry,
    dxf_content: str,
) -> PatternValidationReport:
    issues: list[PatternValidationIssue] = []
    _validate_measurements(pattern, issues)
    _validate_piece_geometry(pattern, issues)
    _validate_seam_lengths(pattern, issues)
    for geometry_issue in pattern.validation_issues:
        _add_issue(
            issues,
            category=(
                "seam"
                if geometry_issue.code == "seam_length_mismatch"
                else "geometry"
            ),
            code=geometry_issue.code,
            severity=geometry_issue.severity,
            piece_id=geometry_issue.piece_id,
            message=geometry_issue.message,
        )
    _validate_dxf(pattern, dxf_content, issues)
    status = (
        "failed"
        if any(issue.severity == "error" for issue in issues)
        else "review_required"
        if any(issue.severity == "warning" for issue in issues)
        else "passed"
    )
    return PatternValidationReport(
        validation_id=f"PV-{uuid4().hex[:12].upper()}",
        status=status,
        validated_at=datetime.now(timezone.utc),
        issues=issues,
    )
