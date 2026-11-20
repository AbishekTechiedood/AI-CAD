from html import escape
from io import StringIO

import ezdxf

from app.schemas.pattern import (
    PatternGeometry,
    PatternPiece,
    Point2D,
)


_SVG_MARGIN_MM = 12.0
_DXF_LAYERS = {
    "CUT": 1,
    "STITCHING": 3,
    "NOTCHES": 4,
    "GRAINLINE": 5,
    "FOLD": 6,
    "DRILL_HOLES": 2,
    "LABELS": 7,
    "ANNOTATIONS": 8,
}


def _svg_path(piece: PatternPiece, y_max: float) -> str:
    commands = []
    for index, segment in enumerate(piece.stitching_line.segments):
        x = segment.start.x
        y = y_max - segment.start.y
        if index == 0:
            commands.append(f"M {x:.3f},{y:.3f}")
        if segment.kind == "line":
            commands.append(
                f"L {segment.end.x:.3f},{y_max - segment.end.y:.3f}"
            )
        else:
            if segment.control1 is None or segment.control2 is None:
                raise ValueError("Bezier segment is missing its control points")
            commands.append(
                "C "
                f"{segment.control1.x:.3f},{y_max - segment.control1.y:.3f} "
                f"{segment.control2.x:.3f},{y_max - segment.control2.y:.3f} "
                f"{segment.end.x:.3f},{y_max - segment.end.y:.3f}"
            )
    commands.append("Z")
    return " ".join(commands)


def _piece_bounds(piece: PatternPiece) -> tuple[float, float, float, float]:
    xs = [point.x for point in piece.cutting_outline]
    ys = [point.y for point in piece.cutting_outline]
    return min(xs), min(ys), max(xs), max(ys)


def render_pattern_svg(pattern: PatternGeometry) -> str:
    all_points = [
        point
        for piece in pattern.pieces
        for point in piece.cutting_outline
    ]
    x_min = min(point.x for point in all_points) - _SVG_MARGIN_MM
    x_max = max(point.x for point in all_points) + _SVG_MARGIN_MM
    y_min = min(point.y for point in all_points) - _SVG_MARGIN_MM
    y_max = max(point.y for point in all_points) + _SVG_MARGIN_MM
    width = x_max - x_min
    height = y_max - y_min

    elements = [
        (
            '<svg xmlns="http://www.w3.org/2000/svg" '
            f'width="{width:.2f}mm" height="{height:.2f}mm" '
            f'viewBox="{x_min:.3f} {-_SVG_MARGIN_MM:.3f} '
            f'{width:.3f} {height:.3f}">'
        ),
        "<defs><marker id=\"grain-arrow\" markerWidth=\"6\" "
        "markerHeight=\"6\" refX=\"3\" refY=\"3\" orient=\"auto\">"
        "<path d=\"M 0 0 L 6 3 L 0 6 z\" fill=\"#2563eb\"/>"
        "</marker></defs>",
        "<style>"
        ".cut{fill:none;stroke:#111;stroke-width:0.6}"
        ".stitch{fill:none;stroke:#2563eb;stroke-width:0.35;"
        "stroke-dasharray:3 2}"
        ".mark{fill:none;stroke:#111;stroke-width:0.5}"
        ".grain{fill:none;stroke:#2563eb;stroke-width:0.5}"
        ".label{font:6px sans-serif;text-anchor:middle}"
        ".annotation{font:4px sans-serif;text-anchor:middle}"
        "</style>",
    ]

    def svg_y(value: float) -> float:
        return y_max - _SVG_MARGIN_MM - value

    for piece in pattern.pieces:
        piece_id = escape(piece.label.piece_id)
        cut_points = " ".join(
            f"{point.x:.3f},{svg_y(point.y):.3f}"
            for point in piece.cutting_outline
        )
        elements.append(
            f'<polygon class="cut" data-piece="{piece_id}" '
            f'points="{cut_points}"/>'
        )
        elements.append(
            f'<path class="stitch" data-piece="{piece_id}" '
            f'd="{_svg_path(piece, y_max - _SVG_MARGIN_MM)}"/>'
        )

        grain_start = piece.grainline.start
        grain_end = piece.grainline.end
        elements.append(
            f'<line class="grain" x1="{grain_start.x:.3f}" '
            f'y1="{svg_y(grain_start.y):.3f}" '
            f'x2="{grain_end.x:.3f}" y2="{svg_y(grain_end.y):.3f}" '
            'marker-end="url(#grain-arrow)"/>'
        )
        grain_mid_x = (grain_start.x + grain_end.x) / 2
        grain_mid_y = svg_y((grain_start.y + grain_end.y) / 2)
        elements.append(
            f'<text class="annotation" x="{grain_mid_x:.3f}" '
            f'y="{grain_mid_y:.3f}">GRAINLINE</text>'
        )

        if piece.fold_line:
            fold_start = piece.fold_line.start
            fold_end = piece.fold_line.end
            elements.append(
                f'<line class="mark" x1="{fold_start.x:.3f}" '
                f'y1="{svg_y(fold_start.y):.3f}" '
                f'x2="{fold_end.x:.3f}" y2="{svg_y(fold_end.y):.3f}" '
                'stroke-dasharray="2 2"/>'
            )

        for notch in piece.notches:
            direction = notch.direction
            perpendicular = Point2D(x=-direction.y, y=direction.x)
            for index in range(notch.count):
                offset = (index - (notch.count - 1) / 2) * 2.5
                center_x = notch.point.x + perpendicular.x * offset
                center_y = notch.point.y + perpendicular.y * offset
                half_depth = notch.depth / 2
                elements.append(
                    f'<line class="mark" '
                    f'x1="{center_x - direction.x * half_depth:.3f}" '
                    f'y1="{svg_y(center_y - direction.y * half_depth):.3f}" '
                    f'x2="{center_x + direction.x * half_depth:.3f}" '
                    f'y2="{svg_y(center_y + direction.y * half_depth):.3f}"/>'
                )

        for hole in piece.drill_holes:
            elements.append(
                f'<circle class="mark" cx="{hole.center.x:.3f}" '
                f'cy="{svg_y(hole.center.y):.3f}" r="{hole.radius:.3f}"/>'
            )
        for dart in piece.darts:
            for point in (dart.leg_start, dart.apex, dart.leg_end):
                elements.append(
                    f'<circle class="mark" cx="{point.x:.3f}" '
                    f'cy="{svg_y(point.y):.3f}" r="0.8"/>'
                )
            elements.append(
                f'<path class="mark" d="M {dart.leg_start.x:.3f},'
                f'{svg_y(dart.leg_start.y):.3f} L {dart.apex.x:.3f},'
                f'{svg_y(dart.apex.y):.3f} L {dart.leg_end.x:.3f},'
                f'{svg_y(dart.leg_end.y):.3f}"/>'
            )

        left, bottom, right, top = _piece_bounds(piece)
        center_x = (left + right) / 2
        center_y = svg_y((bottom + top) / 2)
        label = escape(
            f"{piece.label.piece_name} | Size {piece.label.size} | "
            f"Cut {piece.label.cut_quantity}"
        )
        elements.append(
            f'<text class="label" x="{center_x:.3f}" y="{center_y:.3f}">'
            f"{label}</text>"
        )
        for annotation in piece.annotations:
            start_y = svg_y(annotation.start.y)
            end_y = svg_y(annotation.end.y)
            elements.append(
                f'<line class="mark" x1="{annotation.start.x:.3f}" '
                f'y1="{start_y:.3f}" x2="{annotation.end.x:.3f}" '
                f'y2="{end_y:.3f}"/>'
            )
            text = escape(annotation.text)
            elements.append(
                f'<text class="annotation" '
                f'x="{(annotation.start.x + annotation.end.x) / 2:.3f}" '
                f'y="{(start_y + end_y) / 2 - 1:.3f}">{text}</text>'
            )

    elements.append("</svg>")
    return "\n".join(elements)


def render_pattern_dxf(pattern: PatternGeometry) -> str:
    drawing = ezdxf.new("R2010")
    drawing.header["$INSUNITS"] = ezdxf.units.MM
    for name, color in _DXF_LAYERS.items():
        drawing.layers.new(name, dxfattribs={"color": color})
    modelspace = drawing.modelspace()

    for piece in pattern.pieces:
        modelspace.add_lwpolyline(
            [(point.x, point.y) for point in piece.cutting_outline],
            close=True,
            dxfattribs={"layer": "CUT"},
        )
        for segment in piece.stitching_line.segments:
            if segment.kind == "line":
                modelspace.add_line(
                    (segment.start.x, segment.start.y),
                    (segment.end.x, segment.end.y),
                    dxfattribs={"layer": "STITCHING"},
                )
            else:
                if segment.control1 is None or segment.control2 is None:
                    raise ValueError("Bezier segment is missing its control points")
                modelspace.add_open_spline(
                    [
                        (segment.start.x, segment.start.y),
                        (segment.control1.x, segment.control1.y),
                        (segment.control2.x, segment.control2.y),
                        (segment.end.x, segment.end.y),
                    ],
                    degree=3,
                    dxfattribs={"layer": "STITCHING"},
                )

        for notch in piece.notches:
            direction = notch.direction
            perpendicular = Point2D(x=-direction.y, y=direction.x)
            for index in range(notch.count):
                offset = (index - (notch.count - 1) / 2) * 2.5
                center_x = notch.point.x + perpendicular.x * offset
                center_y = notch.point.y + perpendicular.y * offset
                half_depth = notch.depth / 2
                modelspace.add_line(
                    (
                        center_x - direction.x * half_depth,
                        center_y - direction.y * half_depth,
                    ),
                    (
                        center_x + direction.x * half_depth,
                        center_y + direction.y * half_depth,
                    ),
                    dxfattribs={"layer": "NOTCHES"},
                )

        start = piece.grainline.start
        end = piece.grainline.end
        modelspace.add_line(
            (start.x, start.y),
            (end.x, end.y),
            dxfattribs={"layer": "GRAINLINE"},
        )
        label_point = (
            (start.x + end.x) / 2,
            (start.y + end.y) / 2,
        )
        modelspace.add_text(
            "GRAINLINE",
            height=5,
            dxfattribs={"layer": "LABELS"},
        ).set_placement(label_point)

        if piece.fold_line:
            modelspace.add_line(
                (piece.fold_line.start.x, piece.fold_line.start.y),
                (piece.fold_line.end.x, piece.fold_line.end.y),
                dxfattribs={"layer": "FOLD"},
            )

        for hole in piece.drill_holes:
            modelspace.add_circle(
                (hole.center.x, hole.center.y),
                hole.radius,
                dxfattribs={"layer": "DRILL_HOLES"},
            )
        for dart in piece.darts:
            modelspace.add_line(
                (dart.leg_start.x, dart.leg_start.y),
                (dart.apex.x, dart.apex.y),
                dxfattribs={"layer": "STITCHING"},
            )
            modelspace.add_line(
                (dart.apex.x, dart.apex.y),
                (dart.leg_end.x, dart.leg_end.y),
                dxfattribs={"layer": "STITCHING"},
            )

        left, bottom, right, top = _piece_bounds(piece)
        modelspace.add_mtext(
            f"{piece.label.piece_name}\\PSize {piece.label.size}"
            f"\\PCut {piece.label.cut_quantity}",
            dxfattribs={
                "layer": "LABELS",
                "char_height": 5,
                "insert": ((left + right) / 2, (bottom + top) / 2),
                "attachment_point": 5,
            },
        )
        for annotation in piece.annotations:
            modelspace.add_line(
                (annotation.start.x, annotation.start.y),
                (annotation.end.x, annotation.end.y),
                dxfattribs={"layer": "ANNOTATIONS"},
            )
            modelspace.add_text(
                annotation.text,
                height=3,
                dxfattribs={"layer": "ANNOTATIONS"},
            ).set_placement((
                (annotation.start.x + annotation.end.x) / 2,
                (annotation.start.y + annotation.end.y) / 2,
            ))

    stream = StringIO()
    drawing.write(stream)
    return stream.getvalue()
