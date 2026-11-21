import json

from fastapi import APIRouter, Depends, Query, Response
from app.security import AuthenticatedIdentity, require_roles

from app.persistence.pattern_drafts import (
    PatternDraftRepository,
    get_pattern_draft_repository,
)
from app.schemas.pattern_workflow import (
    GeneratedPatternResponse,
    PatternGenerationRequest,
    PatternTechnicalApprovalRequest,
    PatternVersionComparison,
)
from app.services.approved_pattern_generation import (
    approve_generated_pattern,
    compare_pattern_versions,
    generate_approved_pattern,
    get_generated_pattern,
    list_generated_patterns,
)


router = APIRouter(
    prefix="/api/patterns",
    tags=["Pattern Generation"],
)


@router.post(
    "/{pattern_id}/generate",
    response_model=GeneratedPatternResponse,
    summary="Generate and store a version from an approved pattern draft",
)
def generate_pattern_version(
    pattern_id: str,
    request: PatternGenerationRequest,
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
    identity: AuthenticatedIdentity = Depends(
        require_roles("pattern-maker", "admin")
    ),
):
    return generate_approved_pattern(
        repository,
        pattern_id,
        request,
        identity.subject,
    )


@router.get(
    "/{pattern_id}/generations",
    response_model=list[GeneratedPatternResponse],
    summary="List generated pattern versions",
)
def get_pattern_versions(
    pattern_id: str,
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
):
    return list_generated_patterns(repository, pattern_id)


@router.get(
    "/{pattern_id}/generations/compare",
    response_model=PatternVersionComparison,
    summary="Compare measurement and geometry changes between versions",
)
def compare_pattern_generation_versions(
    pattern_id: str,
    from_version: int = Query(ge=1),
    to_version: int = Query(ge=1),
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
):
    return compare_pattern_versions(
        repository,
        pattern_id,
        from_version,
        to_version,
    )


@router.post(
    "/{pattern_id}/generations/{version}/approve",
    response_model=GeneratedPatternResponse,
    summary="Approve a technically validated pattern version",
)
def approve_pattern_generation(
    pattern_id: str,
    version: int,
    request: PatternTechnicalApprovalRequest,
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
    identity: AuthenticatedIdentity = Depends(
        require_roles("technical-reviewer", "admin")
    ),
):
    return approve_generated_pattern(
        repository,
        pattern_id,
        version,
        request,
        identity.subject,
    )


@router.get(
    "/{pattern_id}/preview",
    response_class=Response,
    summary="Retrieve the generated SVG preview",
)
def get_pattern_preview(
    pattern_id: str,
    version: int | None = Query(default=None, ge=1),
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
):
    generation = get_generated_pattern(repository, pattern_id, version)
    return Response(
        content=generation["svg_content"],
        media_type="image/svg+xml",
        headers={
            "Content-Disposition": (
                f'inline; filename="{pattern_id}_v{generation["version"]}.svg"'
            )
        },
    )


@router.get(
    "/{pattern_id}/export/dxf",
    response_class=Response,
    summary="Download the generated DXF",
)
def export_pattern_dxf(
    pattern_id: str,
    version: int | None = Query(default=None, ge=1),
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
):
    generation = get_generated_pattern(repository, pattern_id, version)
    return Response(
        content=generation["dxf_content"],
        media_type="application/dxf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{pattern_id}_v{generation["version"]}.dxf"'
            )
        },
    )


@router.get(
    "/{pattern_id}/export/json",
    response_class=Response,
    summary="Download the generated editable pattern JSON",
)
def export_pattern_json(
    pattern_id: str,
    version: int | None = Query(default=None, ge=1),
    repository: PatternDraftRepository = Depends(get_pattern_draft_repository),
):
    generation = get_generated_pattern(repository, pattern_id, version)
    return Response(
        content=json.dumps(generation["geometry_json"], indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{pattern_id}_v{generation["version"]}.json"'
            )
        },
    )
