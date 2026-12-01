from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.codex_service import (
    DEFAULT_GENERATION_DIRECTION,
    LandingPageValidationError,
    generate_landing_page,
    validate_landing_page_html,
)
from app.database import get_db
from app.models import Drop, DropStatus, DropVersion, User
from app.schemas import (
    CreateDropRequest,
    DropResponse,
    DropVersionDetailResponse,
    DropVersionSummaryResponse,
    GenerateRequest,
    GenerateResponse,
    PromptHistoryEntry,
    UpdateDropRequest,
)
from app.versions import (
    backfill_drop_versions,
    find_drop_version,
    find_live_version,
    latest_version_number,
    live_version_number,
    load_drop_versions,
    mark_version_live,
    store_drop_version,
)

router = APIRouter()
protected_router = APIRouter(prefix="/drops", tags=["drops"])


async def get_user_drop_or_404(drop_id: str, user_id: str, db: AsyncSession) -> Drop:
    """Return a user's drop or raise a 404 when it does not exist for that owner."""
    result = await db.execute(select(Drop).where(Drop.id == drop_id, Drop.user_id == user_id))
    drop = result.scalar_one_or_none()
    if drop is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Drop not found")
    return drop


async def drop_response(db: AsyncSession, drop: Drop) -> DropResponse:
    """Build a drop response that reports which version is live."""
    response = DropResponse.model_validate(drop)
    response.live_version_number = await live_version_number(db, drop)
    return response


@protected_router.get("/", response_model=list[DropResponse])
async def list_drops(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[DropResponse]:
    """List the authenticated user's drops."""
    result = await db.execute(
        select(Drop).where(Drop.user_id == current_user.id).order_by(Drop.created_at.desc())
    )
    return [await drop_response(db, drop) for drop in result.scalars().all()]


@protected_router.post("/", response_model=DropResponse, status_code=status.HTTP_201_CREATED)
async def create_drop(
    payload: CreateDropRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DropResponse:
    """Create a new draft drop for the authenticated user."""
    drop = Drop(
        user_id=current_user.id,
        name=payload.name,
        description=payload.description,
        vibe=payload.vibe,
        drop_date=payload.drop_date,
        generated_html=None,
        prompt_history=[],
        status=DropStatus.DRAFT,
    )
    db.add(drop)
    await db.commit()
    await db.refresh(drop)
    return await drop_response(db, drop)


@protected_router.get("/{drop_id}", response_model=DropResponse)
async def get_drop(
    drop_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DropResponse:
    """Return a single drop owned by the authenticated user."""
    drop = await get_user_drop_or_404(drop_id, current_user.id, db)
    return await drop_response(db, drop)


@protected_router.put("/{drop_id}", response_model=DropResponse)
async def update_drop(
    drop_id: str,
    payload: UpdateDropRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DropResponse:
    """Update editable metadata for a drop owned by the authenticated user."""
    drop = await get_user_drop_or_404(drop_id, current_user.id, db)

    if payload.name is not None:
        drop.name = payload.name
    if payload.description is not None:
        drop.description = payload.description
    if payload.vibe is not None:
        drop.vibe = payload.vibe
    if payload.drop_date is not None:
        drop.drop_date = payload.drop_date

    await db.commit()
    await db.refresh(drop)
    return await drop_response(db, drop)


@protected_router.delete("/{drop_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_drop(
    drop_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    """Delete a drop owned by the authenticated user."""
    drop = await get_user_drop_or_404(drop_id, current_user.id, db)
    await db.delete(drop)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def version_summary(
    version: DropVersion,
    current_version_number: int,
) -> DropVersionSummaryResponse:
    """Build the list-shaped response for a version."""
    return DropVersionSummaryResponse(
        version_number=version.version_number,
        prompt=version.prompt,
        created_at=version.created_at,
        is_current=version.version_number == current_version_number,
        is_live=version.is_live,
    )


def version_detail(
    version: DropVersion,
    current_version_number: int,
) -> DropVersionDetailResponse:
    """Build the single-version response, including the page HTML."""
    return DropVersionDetailResponse(
        **version_summary(version, current_version_number).model_dump(),
        html=version.html,
    )


@protected_router.get("/{drop_id}/versions", response_model=list[DropVersionSummaryResponse])
async def list_drop_versions(
    drop_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[DropVersionSummaryResponse]:
    """List a drop's page versions oldest to newest, without the page HTML."""
    drop = await get_user_drop_or_404(drop_id, current_user.id, db)
    await backfill_drop_versions(db, drop)
    versions = await load_drop_versions(db, drop)
    current_version_number = versions[-1].version_number if versions else 0
    return [version_summary(version, current_version_number) for version in versions]


@protected_router.get("/{drop_id}/versions/{version_number}", response_model=DropVersionDetailResponse)
async def get_drop_version(
    drop_id: str,
    version_number: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DropVersionDetailResponse:
    """Return one version of a drop's page, including its HTML."""
    drop = await get_user_drop_or_404(drop_id, current_user.id, db)
    await backfill_drop_versions(db, drop)
    version = await find_drop_version(db, drop, version_number)
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found")

    current_version_number = await latest_version_number(db, drop)
    return version_detail(version, current_version_number)


@protected_router.post(
    "/{drop_id}/versions/{version_number}/restore",
    response_model=DropVersionDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def restore_drop_version(
    drop_id: str,
    version_number: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DropVersionDetailResponse:
    """Copy an older version forward as the drop's new current page."""
    drop = await get_user_drop_or_404(drop_id, current_user.id, db)
    await backfill_drop_versions(db, drop)
    version = await find_drop_version(db, drop, version_number)
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found")

    drop.generated_html = version.html
    restored = await store_drop_version(db, drop, html=version.html, prompt=version.prompt)
    return version_detail(restored, restored.version_number)


@protected_router.post("/{drop_id}/generate", response_model=GenerateResponse)
async def generate_drop_landing_page(
    drop_id: str,
    payload: GenerateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> GenerateResponse:
    """Generate or iterate on a landing page and persist the resulting HTML."""
    drop = await get_user_drop_or_404(drop_id, current_user.id, db)
    prompt_used = payload.prompt.strip() or DEFAULT_GENERATION_DIRECTION

    try:
        generated_html = await generate_landing_page(
            name=drop.name,
            description=drop.description,
            vibe=drop.vibe,
            drop_date=drop.drop_date,
            previous_html=drop.generated_html,
            iteration_prompt=prompt_used,
        )
        generated_html = validate_landing_page_html(generated_html)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Landing page generation failed: {exc}",
        ) from exc

    updated_prompt_history = [
        *[PromptHistoryEntry.model_validate(entry).model_dump() for entry in drop.prompt_history],
        {"role": "user", "content": prompt_used},
    ]

    drop.generated_html = generated_html
    drop.prompt_history = updated_prompt_history

    await store_drop_version(db, drop, html=generated_html, prompt=prompt_used)
    await db.refresh(drop)
    return GenerateResponse(html=generated_html, prompt_used=prompt_used)


@protected_router.post("/{drop_id}/publish", response_model=DropResponse)
async def publish_drop(
    drop_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DropResponse:
    """Publish a drop and make its current version the live page."""
    drop = await get_user_drop_or_404(drop_id, current_user.id, db)
    if drop.generated_html is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Generate the landing page before publishing",
        )

    await backfill_drop_versions(db, drop)
    versions = await load_drop_versions(db, drop)
    if not versions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Generate the landing page before publishing",
        )
    current_version = versions[-1]

    try:
        validated_html = validate_landing_page_html(current_version.html)
    except LandingPageValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Stored landing page HTML is invalid: {exc}",
        ) from exc

    current_version.html = validated_html
    drop.generated_html = validated_html
    for version in versions:
        version.is_live = version.version_number == current_version.version_number

    drop.status = DropStatus.PUBLISHED
    await db.commit()
    await db.refresh(drop)
    return await drop_response(db, drop)


@router.get("/public/drops/{drop_id}", response_class=HTMLResponse, tags=["drops"])
async def get_public_drop(drop_id: str, db: AsyncSession = Depends(get_db)) -> HTMLResponse:
    """Return the version that is currently live for a published drop."""
    result = await db.execute(
        select(Drop).where(Drop.id == drop_id, Drop.status == DropStatus.PUBLISHED)
    )
    drop = result.scalar_one_or_none()
    if drop is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Published drop not found")

    live_version = await find_live_version(db, drop)
    if live_version is None:
        await backfill_drop_versions(db, drop)
        live_version = await find_live_version(db, drop)
    if live_version is None:
        first_version = await find_drop_version(db, drop, 1)
        if first_version is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Published drop not found",
            )
        live_version = await mark_version_live(db, drop, first_version)

    return HTMLResponse(content=live_version.html)


router.include_router(protected_router)
