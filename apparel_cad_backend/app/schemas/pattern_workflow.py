from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.pattern import (
    PartialPatternMeasurementMapping,
    PatternConstruction,
    PatternDimension,
    PatternGeometryIssue,
)
from app.schemas.techpack_measurement import (
    MeasurementFlag,
    MeasurementSource,
    MeasurementUnit,
    TechPackMeasurementExtraction,
)


PatternDraftStatus = Literal[
    "measurements_incomplete",
    "review_required",
    "ready_for_approval",
    "approved",
]
PatternMeasurementStatus = Literal[
    "missing",
    "review_required",
    "verified",
    "unreadable",
]
PatternMeasurementOrigin = Literal["ocr", "manual", "derived"] | None
PatternMeasurementAction = Literal["confirm", "enter", "replace"]


class PatternMeasurementCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pom: str | None = None
    description: str | None = None
    value: float | None = None
    unit: MeasurementUnit | None = None
    raw_value: str | None = None
    needs_review: bool = False
    flags: list[MeasurementFlag] = Field(default_factory=list)
    measurement_flags: list[MeasurementFlag] = Field(default_factory=list)
    validation_status: Literal["verified", "review_required", "unreadable"]
    source_references: list[MeasurementSource] = Field(default_factory=list)


class PatternDraftMeasurement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    measurement_id: str
    dimension: PatternDimension
    pom: str | None = None
    value: float | None = None
    unit: MeasurementUnit | None = None
    unit_source: Literal[
        "tech_pack",
        "user_confirmed_override",
        "manual_entry",
    ] | None = None
    origin: PatternMeasurementOrigin = None
    status: PatternMeasurementStatus
    source_references: list[MeasurementSource] = Field(default_factory=list)
    candidates: list[PatternMeasurementCandidate] = Field(default_factory=list)
    source_note: str | None = None
    formula: dict[str, object] | None = None
    entered_by: str | None = None
    entered_at: datetime | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    review_reason: str | None = None
    history: list[dict[str, object]] = Field(default_factory=list)


class PatternDraftPreparationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    garment_type: Literal["tshirt"] = "tshirt"
    size: str = Field(min_length=1, max_length=32)
    measurement_extraction: TechPackMeasurementExtraction
    measurement_unit_override: MeasurementUnit | None = None
    measurement_mapping: PartialPatternMeasurementMapping = Field(
        default_factory=PartialPatternMeasurementMapping,
    )
    created_by: str = Field(min_length=1, max_length=128)


class PatternDraftResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern_id: str
    source_extraction_id: str
    garment_type: str
    size: str
    status: PatternDraftStatus
    measurement_unit_override: MeasurementUnit | None
    created_by: str
    created_at: datetime
    updated_at: datetime
    approved_by: str | None = None
    approved_at: datetime | None = None
    construction: PatternConstruction | None = None
    measurements: list[PatternDraftMeasurement]


class PatternMeasurementUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension: PatternDimension
    action: PatternMeasurementAction
    value: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    unit: MeasurementUnit | None = None
    entered_by: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=512)
    source_note: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def validate_action_fields(self):
        if self.action == "confirm":
            if self.value is not None or self.unit is not None:
                raise ValueError(
                    "Confirm must not include a replacement value or unit"
                )
        elif self.value is None or self.unit is None:
            raise ValueError(
                "Enter and replace actions require a positive value and unit"
            )
        if self.action in {"enter", "replace"} and not (
            self.source_note and self.source_note.strip()
        ):
            raise ValueError(
                "Enter and replace actions require a measurement source note"
            )
        return self


class PatternMeasurementUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    updates: list[PatternMeasurementUpdate] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_unique_dimensions(self):
        dimensions = [update.dimension for update in self.updates]
        if len(dimensions) != len(set(dimensions)):
            raise ValueError("Each dimension can be updated only once per request")
        return self


class PatternDraftApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved_by: str = Field(min_length=1, max_length=128)
    construction: PatternConstruction


class PatternGenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generated_by: str = Field(min_length=1, max_length=128)


class PatternValidationIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal[
        "measurement",
        "geometry",
        "seam",
        "integrity",
        "dxf",
    ]
    code: str
    severity: Literal["error", "warning"]
    piece_id: str | None = None
    message: str


class PatternValidationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    validation_id: str
    status: Literal["passed", "review_required", "failed"]
    validated_at: datetime
    issues: list[PatternValidationIssue] = Field(default_factory=list)


class PatternTechnicalApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved_by: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=512)
    acknowledged_warning_codes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_unique_warning_codes(self):
        codes = self.acknowledged_warning_codes
        if len(codes) != len(set(codes)):
            raise ValueError("Warning codes must be unique")
        return self


class PatternMeasurementChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension: PatternDimension
    before_mm: float | None = None
    after_mm: float | None = None
    delta_mm: float | None = None
    provenance_changed: bool = False


class PatternPieceChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    piece_id: str
    change: Literal["added", "removed", "modified"]
    changed_components: list[str] = Field(default_factory=list)


class PatternVersionComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern_id: str
    from_version: int
    to_version: int
    geometry_identical: bool
    measurement_changes: list[PatternMeasurementChange] = Field(
        default_factory=list
    )
    piece_changes: list[PatternPieceChange] = Field(default_factory=list)


class GeneratedPatternResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generated_pattern_id: str
    pattern_id: str
    version: int = Field(ge=1)
    status: Literal["generated"]
    drafting_profile: str
    geometry_valid: bool
    production_ready: Literal[False] = False
    validation_issues: list[PatternGeometryIssue] = Field(default_factory=list)
    validation: PatternValidationReport | None = None
    technical_approval_status: Literal["not_approved", "approved"] = (
        "not_approved"
    )
    technical_approved_by: str | None = None
    technical_approved_at: datetime | None = None
    production_approval_status: Literal["not_approved"] = "not_approved"
    created_by: str
    created_at: datetime
