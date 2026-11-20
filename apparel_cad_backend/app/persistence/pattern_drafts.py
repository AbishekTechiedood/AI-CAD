from __future__ import annotations

import os
from datetime import datetime
from functools import lru_cache
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, String
from sqlalchemy import Text, UniqueConstraint, create_engine, func, select
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    sessionmaker,
)


class PatternDraftBase(DeclarativeBase):
    pass


class PatternDraftConflictError(RuntimeError):
    pass


class PatternDraftIncompleteError(RuntimeError):
    def __init__(self, dimensions: list[str]):
        super().__init__("Pattern draft has unverified measurements")
        self.dimensions = dimensions


class PatternDraftRecord(PatternDraftBase):
    __tablename__ = "pattern_drafts"

    pattern_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    source_extraction_id: Mapped[str] = mapped_column(String(40), nullable=False)
    garment_type: Mapped[str] = mapped_column(String(32), nullable=False)
    size: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    measurement_unit_override: Mapped[str | None] = mapped_column(String(8))
    extraction_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    construction: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    approved_by: Mapped[str | None] = mapped_column(String(128))
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )


class PatternMeasurementRecord(PatternDraftBase):
    __tablename__ = "pattern_measurements"
    __table_args__ = (
        UniqueConstraint("pattern_id", "dimension", name="uq_pattern_dimension"),
    )

    measurement_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    pattern_id: Mapped[str] = mapped_column(
        ForeignKey("pattern_drafts.pattern_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dimension: Mapped[str] = mapped_column(String(64), nullable=False)
    pom: Mapped[str | None] = mapped_column(String(128))
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(8))
    unit_source: Mapped[str | None] = mapped_column(String(32))
    origin: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    source_references: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON,
        nullable=False,
    )
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    source_note: Mapped[str | None] = mapped_column(String(512))
    formula: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    entered_by: Mapped[str | None] = mapped_column(String(128))
    entered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(128))
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_reason: Mapped[str | None] = mapped_column(String(512))
    history: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)


class GeneratedPatternRecord(PatternDraftBase):
    __tablename__ = "generated_patterns"
    __table_args__ = (
        UniqueConstraint(
            "pattern_id",
            "version",
            name="uq_generated_pattern_version",
        ),
    )

    generated_pattern_id: Mapped[str] = mapped_column(
        String(40),
        primary_key=True,
    )
    pattern_id: Mapped[str] = mapped_column(
        ForeignKey("pattern_drafts.pattern_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_extraction_id: Mapped[str] = mapped_column(String(40), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    drafting_profile: Mapped[str] = mapped_column(String(64), nullable=False)
    geometry_valid: Mapped[bool] = mapped_column(nullable=False)
    production_ready: Mapped[bool] = mapped_column(nullable=False)
    geometry_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    svg_content: Mapped[str] = mapped_column(Text, nullable=False)
    dxf_content: Mapped[str] = mapped_column(Text, nullable=False)
    approved_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )


class PatternValidationRecord(PatternDraftBase):
    __tablename__ = "pattern_validation_records"

    validation_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    generated_pattern_id: Mapped[str] = mapped_column(
        ForeignKey(
            "generated_patterns.generated_pattern_id",
            ondelete="CASCADE",
        ),
        nullable=False,
        unique=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    report_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    validated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )


class PatternTechnicalApprovalRecord(PatternDraftBase):
    __tablename__ = "pattern_technical_approvals"

    approval_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    generated_pattern_id: Mapped[str] = mapped_column(
        ForeignKey(
            "generated_patterns.generated_pattern_id",
            ondelete="CASCADE",
        ),
        nullable=False,
        unique=True,
    )
    approved_by: Mapped[str] = mapped_column(String(128), nullable=False)
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(String(512), nullable=False)
    acknowledged_warning_codes: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
    )


class PatternDraftRepository:
    def __init__(self, database_url: str):
        if database_url.startswith("mysql://"):
            database_url = database_url.replace(
                "mysql://",
                "mysql+pymysql://",
                1,
            )
        self.engine = create_engine(database_url, pool_pre_ping=True)
        PatternDraftBase.metadata.create_all(self.engine)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    def create(
        self,
        draft: dict[str, Any],
        measurements: list[dict[str, Any]],
    ) -> dict[str, Any]:
        with self._sessions.begin() as session:
            session.add(PatternDraftRecord(**draft))
            session.add_all(
                PatternMeasurementRecord(**measurement)
                for measurement in measurements
            )
        return self.get(draft["pattern_id"])

    def get(self, pattern_id: str) -> dict[str, Any] | None:
        with self._sessions() as session:
            draft = session.get(PatternDraftRecord, pattern_id)
            if draft is None:
                return None

            measurements = session.scalars(
                select(PatternMeasurementRecord)
                .where(PatternMeasurementRecord.pattern_id == pattern_id)
                .order_by(PatternMeasurementRecord.dimension)
            ).all()
            return {
                "pattern_id": draft.pattern_id,
                "source_extraction_id": draft.source_extraction_id,
                "garment_type": draft.garment_type,
                "size": draft.size,
                "status": draft.status,
                "measurement_unit_override": draft.measurement_unit_override,
                "extraction_snapshot": draft.extraction_snapshot,
                "construction": draft.construction,
                "created_by": draft.created_by,
                "created_at": draft.created_at,
                "updated_at": draft.updated_at,
                "approved_by": draft.approved_by,
                "approved_at": draft.approved_at,
                "measurements": [
                    self._measurement_data(row) for row in measurements
                ],
            }

    def save(
        self,
        pattern_id: str,
        measurements: list[dict[str, Any]],
        draft_updates: dict[str, Any],
        expected_updated_at: datetime,
    ) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            draft = session.scalar(
                select(PatternDraftRecord)
                .where(PatternDraftRecord.pattern_id == pattern_id)
                .with_for_update()
            )
            if draft is None:
                return None
            if draft.status == "approved":
                raise PatternDraftConflictError(
                    "Approved pattern measurements are immutable"
                )
            if draft.updated_at != expected_updated_at:
                raise PatternDraftConflictError(
                    "Pattern draft changed concurrently; retrieve it and retry"
                )
            for name, value in draft_updates.items():
                setattr(draft, name, value)

            for data in measurements:
                row = session.scalar(
                    select(PatternMeasurementRecord).where(
                        PatternMeasurementRecord.pattern_id == pattern_id,
                        PatternMeasurementRecord.dimension == data["dimension"],
                    )
                )
                if row is None:
                    session.add(PatternMeasurementRecord(**data))
                else:
                    for name, value in data.items():
                        if name != "measurement_id":
                            setattr(row, name, value)
        return self.get(pattern_id)

    def approve(
        self,
        pattern_id: str,
        construction: dict[str, Any],
        approved_by: str,
        approved_at: datetime,
        expected_updated_at: datetime,
    ) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            draft = session.scalar(
                select(PatternDraftRecord)
                .where(PatternDraftRecord.pattern_id == pattern_id)
                .with_for_update()
            )
            if draft is None:
                return None
            if draft.status == "approved":
                raise PatternDraftConflictError(
                    "Pattern draft is already approved"
                )
            if draft.updated_at != expected_updated_at:
                raise PatternDraftConflictError(
                    "Pattern draft changed concurrently; retrieve it and retry"
                )

            measurements = session.scalars(
                select(PatternMeasurementRecord)
                .where(PatternMeasurementRecord.pattern_id == pattern_id)
                .with_for_update()
            ).all()
            incomplete = [
                item.dimension
                for item in measurements
                if (
                    item.status != "verified"
                    or item.value is None
                    or item.unit is None
                )
            ]
            if incomplete:
                raise PatternDraftIncompleteError(incomplete)

            draft.status = "approved"
            draft.construction = construction
            draft.approved_by = approved_by
            draft.approved_at = approved_at
            draft.updated_at = approved_at
        return self.get(pattern_id)

    def create_generation(
        self,
        pattern_id: str,
        generation: dict[str, Any],
        validation: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            draft = session.scalar(
                select(PatternDraftRecord)
                .where(PatternDraftRecord.pattern_id == pattern_id)
                .with_for_update()
            )
            if draft is None:
                return None
            if draft.status != "approved":
                raise PatternDraftConflictError(
                    "Pattern generation requires an approved measurement snapshot"
                )
            latest_version = session.scalar(
                select(func.max(GeneratedPatternRecord.version)).where(
                    GeneratedPatternRecord.pattern_id == pattern_id
                )
            )
            version = (latest_version or 0) + 1
            generated_record = GeneratedPatternRecord(
                **generation,
                pattern_id=pattern_id,
                source_extraction_id=draft.source_extraction_id,
                version=version,
            )
            session.add(generated_record)
            session.add(PatternValidationRecord(
                **validation,
                generated_pattern_id=generation["generated_pattern_id"],
            ))
        return self.get_generation(pattern_id, version=version)

    def approve_generation(
        self,
        generated_pattern_id: str,
        approved_by: str,
        approved_at: datetime,
        reason: str,
        acknowledged_warning_codes: list[str],
    ) -> dict[str, Any] | None:
        with self._sessions.begin() as session:
            generation = session.scalar(
                select(GeneratedPatternRecord)
                .where(
                    GeneratedPatternRecord.generated_pattern_id
                    == generated_pattern_id
                )
                .with_for_update()
            )
            if generation is None:
                return None
            validation = session.scalar(
                select(PatternValidationRecord).where(
                    PatternValidationRecord.generated_pattern_id
                    == generated_pattern_id
                )
            )
            if validation is None:
                raise PatternDraftConflictError(
                    "Technical approval requires a validation report"
                )
            if validation.status == "failed":
                raise PatternDraftConflictError(
                    "Pattern validation errors must be resolved before approval"
                )
            if session.scalar(
                select(PatternTechnicalApprovalRecord).where(
                    PatternTechnicalApprovalRecord.generated_pattern_id
                    == generated_pattern_id
                )
            ) is not None:
                raise PatternDraftConflictError(
                    "Generated pattern version is already technically approved"
                )
            session.add(PatternTechnicalApprovalRecord(
                approval_id=f"PA-{uuid4().hex[:12].upper()}",
                generated_pattern_id=generated_pattern_id,
                approved_by=approved_by,
                approved_at=approved_at,
                reason=reason,
                acknowledged_warning_codes=acknowledged_warning_codes,
            ))
        with self._sessions() as session:
            generation = session.get(
                GeneratedPatternRecord,
                generated_pattern_id,
            )
            if generation is None:
                return None
            return self._generation_data(generation, session)

    def get_generation(
        self,
        pattern_id: str,
        version: int | None = None,
    ) -> dict[str, Any] | None:
        with self._sessions() as session:
            query = select(GeneratedPatternRecord).where(
                GeneratedPatternRecord.pattern_id == pattern_id
            )
            if version is not None:
                query = query.where(GeneratedPatternRecord.version == version)
            else:
                query = query.order_by(GeneratedPatternRecord.version.desc())
            generation = session.scalar(query)
            if generation is None:
                return None
            return self._generation_data(generation, session)

    def list_generations(
        self,
        pattern_id: str,
    ) -> list[dict[str, Any]]:
        with self._sessions() as session:
            generations = session.scalars(
                select(GeneratedPatternRecord)
                .where(GeneratedPatternRecord.pattern_id == pattern_id)
                .order_by(GeneratedPatternRecord.version.desc())
            ).all()
            return [
                self._generation_data(item, session)
                for item in generations
            ]

    @staticmethod
    def _generation_data(
        generation: GeneratedPatternRecord,
        session: Session,
    ) -> dict[str, Any]:
        validation = session.scalar(
            select(PatternValidationRecord).where(
                PatternValidationRecord.generated_pattern_id
                == generation.generated_pattern_id
            )
        )
        approval = session.scalar(
            select(PatternTechnicalApprovalRecord).where(
                PatternTechnicalApprovalRecord.generated_pattern_id
                == generation.generated_pattern_id
            )
        )
        return {
            "generated_pattern_id": generation.generated_pattern_id,
            "pattern_id": generation.pattern_id,
            "source_extraction_id": generation.source_extraction_id,
            "version": generation.version,
            "status": generation.status,
            "drafting_profile": generation.drafting_profile,
            "geometry_valid": generation.geometry_valid,
            "production_ready": generation.production_ready,
            "geometry_json": generation.geometry_json,
            "svg_content": generation.svg_content,
            "dxf_content": generation.dxf_content,
            "approved_snapshot": generation.approved_snapshot,
            "created_by": generation.created_by,
            "created_at": generation.created_at,
            "validation": (
                {
                    "validation_id": validation.validation_id,
                    **validation.report_json,
                }
                if validation is not None
                else None
            ),
            "technical_approval": (
                {
                    "approved_by": approval.approved_by,
                    "approved_at": approval.approved_at,
                    "reason": approval.reason,
                    "acknowledged_warning_codes": (
                        approval.acknowledged_warning_codes
                    ),
                }
                if approval is not None
                else None
            ),
        }

    @staticmethod
    def _measurement_data(
        row: PatternMeasurementRecord,
    ) -> dict[str, Any]:
        return {
            "measurement_id": row.measurement_id,
            "dimension": row.dimension,
            "pom": row.pom,
            "value": row.value,
            "unit": row.unit,
            "unit_source": row.unit_source,
            "origin": row.origin,
            "status": row.status,
            "source_references": row.source_references,
            "candidates": row.candidates,
            "source_note": row.source_note,
            "formula": row.formula,
            "entered_by": row.entered_by,
            "entered_at": row.entered_at,
            "reviewed_by": row.reviewed_by,
            "reviewed_at": row.reviewed_at,
            "review_reason": row.review_reason,
            "history": row.history,
        }


@lru_cache(maxsize=4)
def _repository_for_url(database_url: str) -> PatternDraftRepository:
    return PatternDraftRepository(database_url)


def get_pattern_draft_repository() -> PatternDraftRepository:
    database_url = os.environ.get("PATTERN_DATABASE_URL")
    if not database_url:
        raise HTTPException(
            status_code=503,
            detail=(
                "Pattern draft storage is not configured. Set "
                "PATTERN_DATABASE_URL to a MySQL connection URL."
            ),
        )
    return _repository_for_url(database_url)
