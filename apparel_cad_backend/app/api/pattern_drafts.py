from fastapi import APIRouter, Depends, status
from app.security import AuthenticatedIdentity, require_roles

from app.persistence.pattern_drafts import (
    PatternDraftRepository,
    get_pattern_draft_repository,
)
from app.schemas.pattern_workflow import (
    PatternDraftApprovalRequest,
    PatternDraftPreparationRequest,
    PatternDraftResponse,
    PatternDraftMeasurement,
    PatternMeasurementUpdateRequest,
)
from app.services.pattern_draft_service import (
    approve_pattern_draft,
    get_pattern_draft,
    prepare_pattern_draft,
    update_pattern_measurements,
)


router = APIRouter(
    prefix="/api/patterns",
    tags=["Pattern Drafts"],
)


@router.post(
    "/prepare",
    response_model=PatternDraftResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Prepare a persistent pattern draft from measurements",
)
def prepare_pattern(
    request: PatternDraftPreparationRequest,
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
    identity: AuthenticatedIdentity = Depends(
        require_roles("pattern-maker", "admin")
    ),
):
    return prepare_pattern_draft(repository, request, identity.subject)


@router.get(
    "/{pattern_id}",
    response_model=PatternDraftResponse,
    summary="Retrieve a pattern draft",
)
def retrieve_pattern(
    pattern_id: str,
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
    identity: AuthenticatedIdentity = Depends(
        require_roles("reader", "pattern-maker", "technical-reviewer", "admin")
    ),
):
    return get_pattern_draft(repository, pattern_id)


@router.get(
    "/{pattern_id}/measurements",
    response_model=list[PatternDraftMeasurement],
    summary="Retrieve mapped and reviewable measurements",
)
def retrieve_pattern_measurements(
    pattern_id: str,
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
    identity: AuthenticatedIdentity = Depends(
        require_roles("reader", "pattern-maker", "technical-reviewer", "admin")
    ),
):
    return get_pattern_draft(repository, pattern_id).measurements


@router.put(
    "/{pattern_id}/measurements",
    response_model=PatternDraftResponse,
    summary="Review, correct, or enter pattern measurements",
)
def revise_pattern_measurements(
    pattern_id: str,
    request: PatternMeasurementUpdateRequest,
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
    identity: AuthenticatedIdentity = Depends(
        require_roles("pattern-maker", "admin")
    ),
):
    return update_pattern_measurements(
        repository,
        pattern_id,
        request,
        identity.subject,
    )


@router.post(
    "/{pattern_id}/approve",
    response_model=PatternDraftResponse,
    summary="Approve a complete measurement snapshot and construction",
)
def approve_pattern(
    pattern_id: str,
    request: PatternDraftApprovalRequest,
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
    identity: AuthenticatedIdentity = Depends(
        require_roles("pattern-maker", "admin")
    ),
):
    return approve_pattern_draft(
        repository,
        pattern_id,
        request,
        identity.subject,
    )
