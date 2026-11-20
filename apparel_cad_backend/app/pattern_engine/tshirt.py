from math import hypot

from shapely.geometry import Polygon

from app.schemas.pattern import (
    MappedPatternMeasurement,
    PatternAnnotation,
    PatternConstruction,
    PatternDimension,
    PatternGeometry,
    PatternGeometryIssue,
    PatternLabel,
    PatternLine,
    PatternNotch,
    PatternPath,
    PatternPiece,
    PatternSegment,
    Point2D,
    TShirtPatternRequest,
)
from app.services.measurement_mapping import (
    construction_value_mm,
    map_validated_measurements,
)


_CURVE_STEPS = 32
_CLOSURE_TOLERANCE = 1e-5
_DIMENSION_ORDER = (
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
)


class PatternGeometryError(ValueError):
    pass


def _p(x: float, y: float) -> Point2D:
    return Point2D(x=x, y=y)


def _line(
    name: str,
    start: Point2D,
    end: Point2D,
    seam_type: str,
) -> PatternSegment:
    return PatternSegment(
        kind="line",
        name=name,
        seam_type=seam_type,
        start=start,
        end=end,
    )


def _bezier(
    name: str,
    start: Point2D,
    control1: Point2D,
    control2: Point2D,
    end: Point2D,
    seam_type: str,
) -> PatternSegment:
    return PatternSegment(
        kind="cubic_bezier",
        name=name,
        seam_type=seam_type,
        start=start,
        control1=control1,
        control2=control2,
        end=end,
    )


def _distance(left: Point2D, right: Point2D) -> float:
    return hypot(right.x - left.x, right.y - left.y)


def _bezier_point(segment: PatternSegment, t: float) -> Point2D:
    if segment.control1 is None or segment.control2 is None:
        raise PatternGeometryError("Bezier control points are missing")
    one_minus_t = 1 - t
    return _p(
        one_minus_t**3 * segment.start.x
        + 3 * one_minus_t**2 * t * segment.control1.x
        + 3 * one_minus_t * t**2 * segment.control2.x
        + t**3 * segment.end.x,
        one_minus_t**3 * segment.start.y
        + 3 * one_minus_t**2 * t * segment.control1.y
        + 3 * one_minus_t * t**2 * segment.control2.y
        + t**3 * segment.end.y,
    )


def _bezier_derivative(segment: PatternSegment, t: float) -> tuple[float, float]:
    if segment.control1 is None or segment.control2 is None:
        raise PatternGeometryError("Bezier control points are missing")
    one_minus_t = 1 - t
    dx = (
        3 * one_minus_t**2 * (segment.control1.x - segment.start.x)
        + 6 * one_minus_t * t * (segment.control2.x - segment.control1.x)
        + 3 * t**2 * (segment.end.x - segment.control2.x)
    )
    dy = (
        3 * one_minus_t**2 * (segment.control1.y - segment.start.y)
        + 6 * one_minus_t * t * (segment.control2.y - segment.control1.y)
        + 3 * t**2 * (segment.end.y - segment.control2.y)
    )
    return dx, dy


def _sample_segment(
    segment: PatternSegment,
    steps: int = _CURVE_STEPS,
) -> list[Point2D]:
    if segment.kind == "line":
        return [segment.start, segment.end]
    return [
        _bezier_point(segment, index / steps)
        for index in range(steps + 1)
    ]


def _sample_path(
    path: PatternPath,
) -> tuple[list[Point2D], list[str]]:
    points = []
    edge_types = []
    for segment in path.segments:
        sampled = _sample_segment(segment)
        if not points:
            points.append(sampled[0])
        elif _distance(points[-1], sampled[0]) > _CLOSURE_TOLERANCE:
            raise PatternGeometryError(
                f"Pattern path is discontinuous before {segment.name!r}"
            )
        for point in sampled[1:]:
            points.append(point)
            edge_types.append(segment.seam_type)

    if path.closed:
        if len(points) < 4 or _distance(points[0], points[-1]) > _CLOSURE_TOLERANCE:
            raise PatternGeometryError("Pattern stitching outline is not closed")
        points.pop()
    if len(points) != len(edge_types):
        raise PatternGeometryError("Pattern path edge metadata is inconsistent")
    return points, edge_types


def _signed_area(points: list[Point2D]) -> float:
    return sum(
        points[index].x * points[(index + 1) % len(points)].y
        - points[(index + 1) % len(points)].x * points[index].y
        for index in range(len(points))
    ) / 2


def _cross(left: tuple[float, float], right: tuple[float, float]) -> float:
    return left[0] * right[1] - left[1] * right[0]


def _offset_outline(
    points: list[Point2D],
    edge_types: list[str],
    allowances: dict[str, float],
) -> list[Point2D]:
    if _signed_area(points) < 0:
        count = len(points)
        points = list(reversed(points))
        edge_types = [
            edge_types[(count - 2 - index) % count]
            for index in range(count)
        ]

    offset_edges = []
    for index, start in enumerate(points):
        end = points[(index + 1) % len(points)]
        dx = end.x - start.x
        dy = end.y - start.y
        length = hypot(dx, dy)
        if length == 0:
            raise PatternGeometryError("Pattern outline contains a zero-length edge")
        allowance = allowances[edge_types[index]]
        offset_edges.append((
            (dx, dy),
            (start.x + dy / length * allowance,
             start.y - dx / length * allowance),
            allowance,
        ))

    result = []
    for index, vertex in enumerate(points):
        previous_edge = offset_edges[index - 1]
        next_edge = offset_edges[index]
        previous_direction, previous_point, previous_allowance = previous_edge
        next_direction, next_point, next_allowance = next_edge
        denominator = _cross(previous_direction, next_direction)

        if abs(denominator) < 1e-9:
            result.append(_p(
                (previous_point[0] + next_point[0]) / 2,
                (previous_point[1] + next_point[1]) / 2,
            ))
            continue
        if denominator < 0:
            result.extend((_p(*previous_point), _p(*next_point)))
            continue

        between = (
            next_point[0] - previous_point[0],
            next_point[1] - previous_point[1],
        )
        distance = _cross(between, next_direction) / denominator
        intersection = _p(
            previous_point[0] + distance * previous_direction[0],
            previous_point[1] + distance * previous_direction[1],
        )
        max_allowance = max(previous_allowance, next_allowance)
        if (
            max_allowance > 0
            and _distance(vertex, intersection) > max_allowance * 6
        ):
            result.extend((_p(*previous_point), _p(*next_point)))
        else:
            result.append(intersection)
    return result


def _curve_length(segment: PatternSegment) -> float:
    points = _sample_segment(segment, steps=64)
    return sum(
        _distance(start, end)
        for start, end in zip(points, points[1:])
    )


def _notch(
    segment: PatternSegment,
    name: str,
    t: float,
    count: int,
    depth: float,
) -> PatternNotch:
    point = _bezier_point(segment, t)
    dx, dy = _bezier_derivative(segment, t)
    length = hypot(dx, dy)
    if length == 0:
        raise PatternGeometryError(f"Cannot place notch on {segment.name!r}")
    return PatternNotch(
        name=name,
        point=point,
        direction=_p(-dy / length, dx / length),
        count=count,
        depth=depth,
    )


def _piece(
    *,
    piece_id: str,
    piece_name: str,
    size: str,
    cut_quantity: int,
    segments: list[PatternSegment],
    allowances: dict[str, float],
    grainline: PatternLine,
    fold_line: PatternLine | None,
    notches: list[PatternNotch],
    annotations: list[PatternAnnotation],
) -> PatternPiece:
    path = PatternPath(segments=segments, closed=True)
    points, edge_types = _sample_path(path)
    cut_points = _offset_outline(points, edge_types, allowances)
    return PatternPiece(
        label=PatternLabel(
            piece_id=piece_id,
            piece_name=piece_name,
            size=size,
            cut_quantity=cut_quantity,
        ),
        stitching_line=path,
        cutting_outline=cut_points,
        seam_allowances_mm=allowances,
        grainline=grainline,
        fold_line=fold_line,
        notches=notches,
        annotations=annotations,
    )


def _make_body_piece(
    *,
    piece_id: str,
    piece_name: str,
    size: str,
    chest_half: float,
    body_length: float,
    shoulder_half: float,
    armhole_depth: float,
    neck_half: float,
    neck_depth: float,
    shoulder_drop: float,
    allowances: dict[str, float],
    notch_depth: float,
    front: bool,
) -> PatternPiece:
    center_hem = _p(0, 0)
    side_hem = _p(chest_half, 0)
    underarm = _p(chest_half, body_length - armhole_depth)
    shoulder_tip = _p(shoulder_half, body_length - shoulder_drop)
    neck_shoulder = _p(neck_half, body_length)
    center_neck = _p(0, body_length - neck_depth)

    arm_span = chest_half - shoulder_half
    armhole_name = "front_armhole" if front else "back_armhole"
    control_profile = (
        (0.18, 0.36, 0.30, 0.12)
        if front
        else (0.14, 0.30, 0.34, 0.08)
    )
    armhole = _bezier(
        armhole_name,
        underarm,
        _p(
            chest_half - arm_span * control_profile[0],
            underarm.y + armhole_depth * control_profile[1],
        ),
        _p(
            shoulder_half + arm_span * control_profile[2],
            shoulder_tip.y - armhole_depth * control_profile[3],
        ),
        shoulder_tip,
        "armhole",
    )
    neck = _bezier(
        "front_neckline" if front else "back_neckline",
        neck_shoulder,
        _p(neck_half * 0.98, body_length - neck_depth * 0.25),
        _p(neck_half * 0.72, body_length - neck_depth),
        center_neck,
        "neckline",
    )
    segments = [
        _line("hem", center_hem, side_hem, "hem"),
        _line("side_seam", side_hem, underarm, "side"),
        armhole,
        _line("shoulder_seam", shoulder_tip, neck_shoulder, "shoulder"),
        neck,
        _line("center_fold", center_neck, center_hem, "fold"),
    ]
    notch = _notch(
        armhole,
        "front_armhole_single" if front else "back_armhole_double",
        0.48,
        1 if front else 2,
        notch_depth,
    )
    offset = max(allowances.values()) * 1.5
    annotations = [
        PatternAnnotation(
            text=f"Half chest {chest_half:.1f} mm",
            start=_p(0, -offset),
            end=_p(chest_half, -offset),
        ),
        PatternAnnotation(
            text=f"Body length {body_length:.1f} mm",
            start=_p(-offset, 0),
            end=_p(-offset, body_length),
        ),
    ]
    return _piece(
        piece_id=piece_id,
        piece_name=piece_name,
        size=size,
        cut_quantity=1,
        segments=segments,
        allowances=allowances,
        grainline=PatternLine(
            start=_p(chest_half * 0.5, body_length * 0.2),
            end=_p(chest_half * 0.5, body_length * 0.8),
        ),
        fold_line=PatternLine(start=center_hem, end=center_neck),
        notches=[notch],
        annotations=annotations,
    )


def _make_sleeve_piece(
    *,
    size: str,
    sleeve_length: float,
    bicep_half_width: float,
    opening_half_width: float,
    cap_height: float,
    allowances: dict[str, float],
    notch_depth: float,
) -> PatternPiece:
    left_cuff = _p(-opening_half_width, 0)
    right_cuff = _p(opening_half_width, 0)
    left_underarm = _p(-bicep_half_width, sleeve_length)
    right_underarm = _p(bicep_half_width, sleeve_length)
    cap_apex = _p(0, sleeve_length + cap_height)

    right_cap = _bezier(
        "sleeve_cap_back",
        right_underarm,
        _p(bicep_half_width * 0.82,
           sleeve_length + cap_height * 0.42),
        _p(bicep_half_width * 0.24,
           sleeve_length + cap_height * 0.94),
        cap_apex,
        "sleeve_cap",
    )
    left_cap = _bezier(
        "sleeve_cap_front",
        cap_apex,
        _p(-bicep_half_width * 0.24,
           sleeve_length + cap_height * 0.94),
        _p(-bicep_half_width * 0.82,
           sleeve_length + cap_height * 0.42),
        left_underarm,
        "sleeve_cap",
    )
    segments = [
        _line("sleeve_opening", left_cuff, right_cuff, "sleeve_opening"),
        _line("right_sleeve_seam", right_cuff, right_underarm, "sleeve_side"),
        right_cap,
        left_cap,
        _line("left_sleeve_seam", left_underarm, left_cuff, "sleeve_side"),
    ]
    offset = max(allowances.values()) * 1.5
    return _piece(
        piece_id="sleeve",
        piece_name="Sleeve",
        size=size,
        cut_quantity=2,
        segments=segments,
        allowances=allowances,
        grainline=PatternLine(
            start=_p(0, sleeve_length * 0.15),
            end=_p(0, sleeve_length + cap_height * 0.65),
        ),
        fold_line=None,
        notches=[
            _notch(right_cap, "sleeve_back_double", 0.52, 2, notch_depth),
            _notch(left_cap, "sleeve_front_single", 0.48, 1, notch_depth),
        ],
        annotations=[
            PatternAnnotation(
                text=f"Sleeve length {sleeve_length:.1f} mm",
                start=_p(-opening_half_width - offset, 0),
                end=_p(-opening_half_width - offset, sleeve_length),
            )
        ],
    )


def _path_lengths(
    pieces: list[PatternPiece],
) -> dict[str, float]:
    lengths = {}
    for piece in pieces:
        for segment in piece.stitching_line.segments:
            if segment.name in {
                "front_armhole",
                "back_armhole",
                "sleeve_cap_front",
                "sleeve_cap_back",
            }:
                lengths[segment.name] = _curve_length(segment)
    return lengths


def _validate_geometry(
    pieces: list[PatternPiece],
    sleeve_cap_ease: float,
    seam_match_tolerance: float,
) -> list[PatternGeometryIssue]:
    issues = []
    for piece in pieces:
        stitch_points, _ = _sample_path(piece.stitching_line)
        stitch_polygon = Polygon(
            [(point.x, point.y) for point in stitch_points]
        )
        cut_polygon = Polygon(
            [(point.x, point.y) for point in piece.cutting_outline]
        )
        if not stitch_polygon.is_valid or stitch_polygon.area <= 0:
            issues.append(PatternGeometryIssue(
                code="invalid_stitching_outline",
                severity="error",
                piece_id=piece.label.piece_id,
                message="Stitching outline is open, self-intersecting, or has no area.",
            ))
        if not cut_polygon.is_valid or cut_polygon.area <= 0:
            issues.append(PatternGeometryIssue(
                code="invalid_cutting_outline",
                severity="error",
                piece_id=piece.label.piece_id,
                message="Cutting outline is self-intersecting or has no area.",
            ))

    lengths = _path_lengths(pieces)
    body_armholes = (
        lengths["front_armhole"] + lengths["back_armhole"]
    )
    sleeve_cap = (
        lengths["sleeve_cap_front"] + lengths["sleeve_cap_back"]
    )
    expected_cap = body_armholes + sleeve_cap_ease
    if abs(sleeve_cap - expected_cap) > seam_match_tolerance:
        issues.append(PatternGeometryIssue(
            code="seam_length_mismatch",
            severity="warning",
            piece_id="sleeve",
            message=(
                f"Sleeve cap length {sleeve_cap:.1f} mm does not match "
                f"front/back armholes plus configured ease "
                f"({expected_cap:.1f} mm) within "
                f"{seam_match_tolerance:.1f} mm."
            ),
        ))
    return issues


def _validate_dimensions(
    values: dict[str, float],
    shoulder_drop: float,
) -> None:
    if values["half_chest"] <= values["shoulder_width"] / 2:
        raise PatternGeometryError(
            "Half-chest width must exceed half the shoulder width"
        )
    if values["shoulder_width"] / 2 <= values["neck_width"] / 2:
        raise PatternGeometryError(
            "Half shoulder width must exceed half the neck width"
        )
    if values["armhole_depth"] >= values["body_length"] - max(
        values["front_neck_depth"],
        values["back_neck_depth"],
    ):
        raise PatternGeometryError(
            "Armhole depth must be less than the usable body length"
        )
    if shoulder_drop >= values["armhole_depth"]:
        raise PatternGeometryError(
            "Shoulder drop must be less than armhole depth"
        )


def generate_tshirt_pattern(request: TShirtPatternRequest) -> PatternGeometry:
    mapped = map_validated_measurements(request)
    return generate_tshirt_pattern_from_mapped(
        size=request.size,
        construction=request.construction,
        mapped=mapped,
    )


def generate_tshirt_pattern_from_mapped(
    *,
    size: str,
    construction: PatternConstruction,
    mapped: dict[PatternDimension, MappedPatternMeasurement],
) -> PatternGeometry:
    missing_dimensions = [
        dimension
        for dimension in _DIMENSION_ORDER
        if dimension not in mapped
    ]
    if missing_dimensions:
        raise PatternGeometryError(
            "Approved measurement snapshot is missing required dimensions: "
            + ", ".join(missing_dimensions)
        )

    values = {key: mapped[key].value_mm for key in _DIMENSION_ORDER}
    construction_unit = construction.unit
    shoulder_drop = construction_value_mm(
        construction.shoulder_drop,
        construction_unit,
    )
    sleeve_cap_height = construction_value_mm(
        construction.sleeve_cap_height,
        construction_unit,
    )
    sleeve_cap_ease = construction_value_mm(
        construction.sleeve_cap_ease,
        construction_unit,
    )
    seam_match_tolerance = construction_value_mm(
        construction.seam_match_tolerance,
        construction_unit,
    )
    notch_depth = construction_value_mm(
        construction.notch_depth,
        construction_unit,
    )
    allowances = {
        seam_type: construction_value_mm(amount, construction_unit)
        for seam_type, amount
        in construction.seam_allowances.model_dump().items()
    }

    _validate_dimensions(values, shoulder_drop)
    if values["bicep_half_width"] < values["sleeve_opening_half_width"]:
        raise PatternGeometryError(
            "Sleeve opening half-width cannot exceed bicep half-width"
        )

    front = _make_body_piece(
        piece_id="front",
        piece_name="Front body",
        size=size,
        chest_half=values["half_chest"],
        body_length=values["body_length"],
        shoulder_half=values["shoulder_width"] / 2,
        armhole_depth=values["armhole_depth"],
        neck_half=values["neck_width"] / 2,
        neck_depth=values["front_neck_depth"],
        shoulder_drop=shoulder_drop,
        allowances=allowances,
        notch_depth=notch_depth,
        front=True,
    )
    back = _make_body_piece(
        piece_id="back",
        piece_name="Back body",
        size=size,
        chest_half=values["half_chest"],
        body_length=values["body_length"],
        shoulder_half=values["shoulder_width"] / 2,
        armhole_depth=values["armhole_depth"],
        neck_half=values["neck_width"] / 2,
        neck_depth=values["back_neck_depth"],
        shoulder_drop=shoulder_drop,
        allowances=allowances,
        notch_depth=notch_depth,
        front=False,
    )
    sleeve = _make_sleeve_piece(
        size=size,
        sleeve_length=values["sleeve_length"],
        bicep_half_width=values["bicep_half_width"],
        opening_half_width=values["sleeve_opening_half_width"],
        cap_height=sleeve_cap_height,
        allowances=allowances,
        notch_depth=notch_depth,
    )
    pieces = [front, back, sleeve]
    issues = _validate_geometry(
        pieces,
        sleeve_cap_ease,
        seam_match_tolerance,
    )
    geometry_valid = not any(issue.severity == "error" for issue in issues)
    return PatternGeometry(
        size=size,
        drafting_profile="basic_tshirt_v1",
        construction=construction,
        pieces=pieces,
        measurement_inputs=[
            mapped[dimension]
            for dimension in _DIMENSION_ORDER
        ],
        geometry_valid=geometry_valid,
        validation_issues=issues,
        validation_note=(
            "Deterministic preliminary block only. Verify fit, seam compatibility, "
            "construction, and test garments before manufacturing."
        ),
    )
