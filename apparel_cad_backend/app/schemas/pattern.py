from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.techpack_measurement import (
    MeasurementSource,
    TechPackMeasurementExtraction,
)


PatternUnit = Literal["mm", "cm", "in"]
PatternDimension = Literal[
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
]
SeamType = Literal[
    "fold",
    "hem",
    "side",
    "shoulder",
    "armhole",
    "neckline",
    "sleeve_side",
    "sleeve_cap",
    "sleeve_opening",
]

class Point2D(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: float = Field(allow_inf_nan=False)
    y: float = Field(allow_inf_nan=False)


class PatternMeasurementMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    half_chest: str = Field(min_length=1, description="POM code or exact description")
    body_length: str = Field(min_length=1, description="POM code or exact description")
    shoulder_width: str = Field(min_length=1, description="POM code or exact description")
    armhole_depth: str = Field(min_length=1, description="POM code or exact description")
    neck_width: str = Field(min_length=1, description="POM code or exact description")
    front_neck_depth: str = Field(min_length=1, description="POM code or exact description")
    back_neck_depth: str = Field(min_length=1, description="POM code or exact description")
    sleeve_length: str = Field(min_length=1, description="POM code or exact description")
    bicep_half_width: str = Field(min_length=1, description="POM code or exact description")
    sleeve_opening_half_width: str = Field(
        min_length=1,
        description="POM code or exact description",
    )

    @model_validator(mode="after")
    def validate_references(self):
        if any(not value.strip() for value in self.model_dump().values()):
            raise ValueError("Measurement mapping references cannot be empty")
        return self


class PartialPatternMeasurementMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    half_chest: str | None = Field(
        default=None,
        min_length=1,
        description="Optional POM code or exact description override",
    )
    body_length: str | None = Field(
        default=None,
        min_length=1,
        description="Optional POM code or exact description override",
    )
    shoulder_width: str | None = Field(
        default=None,
        min_length=1,
        description="Optional POM code or exact description override",
    )
    armhole_depth: str | None = Field(
        default=None,
        min_length=1,
        description="Optional POM code or exact description override",
    )
    neck_width: str | None = Field(
        default=None,
        min_length=1,
        description="Optional POM code or exact description override",
    )
    front_neck_depth: str | None = Field(
        default=None,
        min_length=1,
        description="Optional POM code or exact description override",
    )
    back_neck_depth: str | None = Field(
        default=None,
        min_length=1,
        description="Optional POM code or exact description override",
    )
    sleeve_length: str | None = Field(
        default=None,
        min_length=1,
        description="Optional POM code or exact description override",
    )
    bicep_half_width: str | None = Field(
        default=None,
        min_length=1,
        description="Optional POM code or exact description override",
    )
    sleeve_opening_half_width: str | None = Field(
        default=None,
        min_length=1,
        description="Optional POM code or exact description override",
    )


class SeamAllowanceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fold: float = Field(ge=0, allow_inf_nan=False)
    hem: float = Field(ge=0, allow_inf_nan=False)
    side: float = Field(ge=0, allow_inf_nan=False)
    shoulder: float = Field(ge=0, allow_inf_nan=False)
    armhole: float = Field(ge=0, allow_inf_nan=False)
    neckline: float = Field(ge=0, allow_inf_nan=False)
    sleeve_side: float = Field(ge=0, allow_inf_nan=False)
    sleeve_cap: float = Field(ge=0, allow_inf_nan=False)
    sleeve_opening: float = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_fold_allowance(self):
        if self.fold != 0:
            raise ValueError("Fold lines must have zero seam allowance")
        return self


class PatternConstruction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: PatternUnit
    shoulder_drop: float = Field(gt=0, allow_inf_nan=False)
    sleeve_cap_height: float = Field(gt=0, allow_inf_nan=False)
    sleeve_cap_ease: float = Field(ge=0, allow_inf_nan=False)
    seam_match_tolerance: float = Field(gt=0, allow_inf_nan=False)
    notch_depth: float = Field(gt=0, allow_inf_nan=False)
    seam_allowances: SeamAllowanceSettings


class TShirtPatternRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: str = Field(min_length=1, max_length=32)
    measurement_extraction: TechPackMeasurementExtraction
    measurement_mapping: PatternMeasurementMapping
    measurement_unit_override: Literal["cm", "in"] | None = None
    construction: PatternConstruction


class TShirtPatternFromExtractionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: str = Field(min_length=1, max_length=32)
    measurement_extraction: TechPackMeasurementExtraction
    measurement_mapping: PartialPatternMeasurementMapping = Field(
        default_factory=PartialPatternMeasurementMapping,
        description=(
            "Optional exact POM/description overrides for measurements that "
            "cannot be identified from their extracted labels."
        ),
    )
    measurement_unit_override: Literal["cm", "in"] | None = Field(
        default=None,
        description=(
            "Optional user-confirmed unit for extracted values whose unit "
            "is unknown. Explicit units on individual values take precedence."
        ),
    )
    construction: PatternConstruction


class PatternSegment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["line", "cubic_bezier"]
    name: str
    seam_type: SeamType
    start: Point2D
    end: Point2D
    control1: Point2D | None = None
    control2: Point2D | None = None

    @model_validator(mode="after")
    def validate_controls(self):
        has_controls = self.control1 is not None and self.control2 is not None
        if self.kind == "cubic_bezier" and not has_controls:
            raise ValueError("Cubic Bezier segments require two control points")
        if self.kind == "line" and (
            self.control1 is not None or self.control2 is not None
        ):
            raise ValueError("Line segments cannot contain Bezier control points")
        return self


class PatternPath(BaseModel):
    model_config = ConfigDict(extra="forbid")

    segments: list[PatternSegment] = Field(min_length=1)
    closed: bool = True


class PatternLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: Point2D
    end: Point2D


class PatternLabel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    piece_id: str
    piece_name: str
    size: str
    orientation_degrees: float = 0.0
    cut_quantity: int = Field(ge=1)


class PatternNotch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    point: Point2D
    direction: Point2D
    count: Literal[1, 2]
    depth: float = Field(gt=0)


class PatternDrillHole(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    center: Point2D
    radius: float = Field(gt=0)


class PatternDart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    apex: Point2D
    leg_start: Point2D
    leg_end: Point2D
    intake: float = Field(gt=0)


class PatternAnnotation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    start: Point2D
    end: Point2D


class PatternPiece(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: PatternLabel
    stitching_line: PatternPath
    cutting_outline: list[Point2D] = Field(min_length=4)
    seam_allowances_mm: dict[SeamType, float]
    grainline: PatternLine
    fold_line: PatternLine | None = None
    notches: list[PatternNotch] = Field(default_factory=list)
    drill_holes: list[PatternDrillHole] = Field(default_factory=list)
    darts: list[PatternDart] = Field(default_factory=list)
    annotations: list[PatternAnnotation] = Field(default_factory=list)


class PatternGeometryIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Literal[
        "invalid_stitching_outline",
        "invalid_cutting_outline",
        "seam_length_mismatch",
    ]
    severity: Literal["error", "warning"]
    piece_id: str | None = None
    message: str


class MappedPatternMeasurement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension: PatternDimension
    value_mm: float = Field(gt=0, allow_inf_nan=False)
    unit_used: Literal["cm", "in"]
    unit_source: Literal[
        "tech_pack",
        "user_confirmed_override",
        "manual_entry",
    ]
    origin: Literal["ocr", "manual", "derived"] = "ocr"
    pom: str
    description: str | None = None
    source_references: list[MeasurementSource] = Field(default_factory=list)
    entered_by: str | None = None
    reviewed_by: str | None = None
    formula: dict[str, object] | None = None


class PatternGeometry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: str
    unit: Literal["mm"] = "mm"
    drafting_profile: str
    construction: PatternConstruction | None = None
    pieces: list[PatternPiece] = Field(min_length=3)
    measurement_inputs: list[MappedPatternMeasurement]
    geometry_valid: bool
    production_ready: Literal[False] = False
    validation_issues: list[PatternGeometryIssue] = Field(default_factory=list)
    validation_note: str
