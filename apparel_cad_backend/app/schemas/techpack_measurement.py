from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


MeasurementUnit = Literal["cm", "in"]
RecordValidationStatus = Literal["verified", "review_required", "unreadable"]
OverallValidationStatus = Literal[
    "verified",
    "manual_review_required",
    "unreadable",
]
MeasurementFlag = Literal[
    "missing_value",
    "unreadable_value",
    "duplicate_pom",
    "conflicting_values",
    "duplicate_ocr_observation",
    "possible_ocr_artifact",
    "possible_anomalous_value",
]
MeasurementIssueCode = Literal[
    "missing_value",
    "unreadable_value",
    "duplicate_pom",
    "conflicting_values",
    "duplicate_ocr_observation",
    "possible_ocr_artifact",
    "possible_anomalous_value",
]


class MeasurementSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit_type: Literal["page", "worksheet", "image"]
    page_number: int | None = None
    worksheet_name: str | None = None
    filename: str | None = None
    table_index: int
    row_number: int


class SizeMeasurement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: str | None = None
    value: float | None = None
    unit: MeasurementUnit | None = None
    raw_value: str | None = None
    needs_review: bool = False
    flags: list[MeasurementFlag] = Field(default_factory=list)
    validation_status: RecordValidationStatus = "review_required"
    confidence: float = 0.0


class MeasurementTolerance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plus: float | None = None
    minus: float | None = None
    unit: MeasurementUnit | None = None
    raw: str


class MeasurementObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    size_values: list[SizeMeasurement]
    tolerance: MeasurementTolerance | None = None
    measurement_method: str | None = None
    source: MeasurementSource
    source_references: list[MeasurementSource] = Field(default_factory=list)


class TechPackMeasurement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pom: str | None = None
    observations: list[MeasurementObservation]
    flags: list[MeasurementFlag] = Field(default_factory=list)
    validation_status: RecordValidationStatus = "review_required"
    confidence: float = 0.0


class MeasurementExtractionIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: MeasurementIssueCode
    pom: str | None = None
    message: str
    sources: list[MeasurementSource]


class TechPackMeasurementExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    measurements: list[TechPackMeasurement]
    issues: list[MeasurementExtractionIssue]
    source_units_processed: int


class MeasurementValidationIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pom: str | None = None
    issue: MeasurementIssueCode
    source_page: int | None = None
    source_pages: list[int] = Field(default_factory=list)
    size: str | None = None
    observed_value: str | None = None
    action: str
    sources: list[MeasurementSource] = Field(default_factory=list)


class MeasurementValidation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: OverallValidationStatus
    total_records: int
    validated_records: int
    review_required: int
    unreadable_records: int
    confidence_method: str
    confidence_note: str
    issues: list[MeasurementValidationIssue]
