from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Drop, DropStatus, DropVersion


async def latest_version_number(db: AsyncSession, drop: Drop) -> int:
    """Return the highest version number stored for a drop, or 0 when it has none."""
    highest_version = await db.scalar(
        select(func.max(DropVersion.version_number)).where(DropVersion.drop_id == drop.id)
    )
    return highest_version or 0


async def load_drop_versions(db: AsyncSession, drop: Drop) -> list[DropVersion]:
    """Return a drop's versions ordered oldest to newest."""
    result = await db.execute(
        select(DropVersion)
        .where(DropVersion.drop_id == drop.id)
        .order_by(DropVersion.version_number)
    )
    return list(result.scalars().all())


async def find_drop_version(
    db: AsyncSession,
    drop: Drop,
    version_number: int,
) -> DropVersion | None:
    """Return one numbered version of a drop, or None when it does not exist."""
    return await db.scalar(
        select(DropVersion).where(
            DropVersion.drop_id == drop.id,
            DropVersion.version_number == version_number,
        )
    )


async def find_live_version(db: AsyncSession, drop: Drop) -> DropVersion | None:
    """Return the version a drop's public URL serves, or None when no version is live."""
    return await db.scalar(
        select(DropVersion)
        .where(
            DropVersion.drop_id == drop.id,
            DropVersion.is_live.is_(True),
        )
        .order_by(DropVersion.version_number.desc())
        .limit(1)
    )


async def live_version_number(db: AsyncSession, drop: Drop) -> int | None:
    """Return the version number of the drop's live page, or None when nothing is live."""
    live_version = await find_live_version(db, drop)
    return live_version.version_number if live_version else None


async def mark_version_live(
    db: AsyncSession,
    drop: Drop,
    version: DropVersion,
) -> DropVersion:
    """Make one version the live page and clear the flag on the drop's other versions."""
    for candidate in await load_drop_versions(db, drop):
        candidate.is_live = candidate.version_number == version.version_number

    await db.commit()
    await db.refresh(version)
    return version


async def store_drop_version(
    db: AsyncSession,
    drop: Drop,
    html: str,
    prompt: str,
) -> DropVersion:
    """Store a page as the next numbered version of a drop and commit it."""
    version = DropVersion(
        drop_id=drop.id,
        version_number=(await latest_version_number(db, drop)) + 1,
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
