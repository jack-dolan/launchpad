from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Drop, DropStatus, DropVersion


async def store_drop_version(
    db: AsyncSession,
    drop: Drop,
    html: str,
    prompt: str,
) -> DropVersion:
    """Store a page as the next numbered version of a drop and commit it."""
    highest_version = await db.scalar(
        select(func.max(DropVersion.version_number)).where(DropVersion.drop_id == drop.id)
    )
    version = DropVersion(
        drop_id=drop.id,
        version_number=(highest_version or 0) + 1,
        html=html,
        prompt=prompt,
        is_live=False,
    )
    db.add(version)
    await db.commit()
    await db.refresh(version)
    return version


async def backfill_drop_versions(db: AsyncSession, drop: Drop) -> DropVersion | None:
    """Store a drop's existing page as version 1 when it has no versions yet.

    Returns the created version, or None when the drop has no page or already has versions.
    Commits the new row so repeated calls never add a second version.
    """
    if not drop.generated_html:
        return None

    existing_versions = await db.scalar(
        select(func.count()).select_from(DropVersion).where(DropVersion.drop_id == drop.id)
    )
    if existing_versions:
        return None

    last_prompt = drop.prompt_history[-1].get("content", "") if drop.prompt_history else ""

    version = DropVersion(
        drop_id=drop.id,
        version_number=1,
        html=drop.generated_html,
        prompt=last_prompt,
        is_live=drop.status == DropStatus.PUBLISHED,
    )
    db.add(version)
    await db.commit()
    await db.refresh(version)
    return version
