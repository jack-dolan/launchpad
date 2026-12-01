from collections.abc import Awaitable, Callable

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import routers
from app.models import Drop, DropStatus, DropVersion
from app.versions import backfill_drop_versions


pytestmark = pytest.mark.asyncio


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def drop_payload(name: str = "Versioned Drop") -> dict[str, str]:
    return {
        "name": name,
        "description": "A limited drop built for midnight chaos.",
        "vibe": "streetwear hype",
        "drop_date": "2026-08-01T20:00:00Z",
    }


async def create_drop(async_client: AsyncClient, token: str, name: str) -> dict[str, str]:
    response = await async_client.post(
        "/drops/",
        json=drop_payload(name),
        headers=auth_headers(token),
    )

    assert response.status_code == 201
    return response.json()


async def load_versions(
    db_session_maker: async_sessionmaker[AsyncSession],
    drop_id: str,
) -> list[DropVersion]:
    async with db_session_maker() as session:
        result = await session.execute(
            select(DropVersion)
            .where(DropVersion.drop_id == drop_id)
            .order_by(DropVersion.version_number)
        )
        return list(result.scalars().all())


async def test_two_generates_store_versions_one_and_two(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token, "Two Version Drop")
    pages = [
        "<!DOCTYPE html><html><body>first page</body></html>",
        "<!DOCTYPE html><html><body>second page</body></html>",
    ]
    prompts = ["Add a dramatic countdown hero.", "Make the hero darker."]
    remaining_pages = iter(pages)

    async def fake_generate_landing_page(**_: object) -> str:
        return next(remaining_pages)

    monkeypatch.setattr(routers.drops, "generate_landing_page", fake_generate_landing_page)

    for prompt in prompts:
        response = await async_client.post(
            f"/drops/{drop['id']}/generate",
            json={"prompt": prompt},
            headers=auth_headers(auth_token),
        )
        assert response.status_code == 200

    versions = await load_versions(db_session_maker, drop["id"])

    assert [version.version_number for version in versions] == [1, 2]
    assert [version.html for version in versions] == pages
    assert [version.prompt for version in versions] == prompts
    assert [version.is_live for version in versions] == [False, False]

    async with db_session_maker() as session:
        stored_drop = await session.get(Drop, drop["id"])

    assert stored_drop is not None
    assert stored_drop.generated_html == pages[1]


async def test_backfill_marks_published_page_as_live_version_one(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    drop = await create_drop(async_client, auth_token, "Published Without Versions")
    stored_html = "<!DOCTYPE html><html><body>already live</body></html>"

    async with db_session_maker() as session:
        stored_drop = await session.get(Drop, drop["id"])
        assert stored_drop is not None
        stored_drop.generated_html = stored_html
        stored_drop.prompt_history = [{"role": "user", "content": "Build the first page."}]
        stored_drop.status = DropStatus.PUBLISHED
        await session.commit()

        created = await backfill_drop_versions(session, stored_drop)
        repeated = await backfill_drop_versions(session, stored_drop)

    assert created is not None
    assert created.version_number == 1
    assert created.html == stored_html
    assert created.prompt == "Build the first page."
    assert created.is_live is True
    assert repeated is None

    versions = await load_versions(db_session_maker, drop["id"])
    assert len(versions) == 1


async def test_backfill_leaves_draft_page_not_live(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    drop = await create_drop(async_client, auth_token, "Draft Without Versions")

    async with db_session_maker() as session:
        stored_drop = await session.get(Drop, drop["id"])
        assert stored_drop is not None
        stored_drop.generated_html = "<!DOCTYPE html><html><body>draft page</body></html>"
        await session.commit()

        created = await backfill_drop_versions(session, stored_drop)
        repeated = await backfill_drop_versions(session, stored_drop)

    assert created is not None
    assert created.version_number == 1
    assert created.prompt == ""
    assert created.is_live is False
    assert repeated is None

    versions = await load_versions(db_session_maker, drop["id"])
    assert len(versions) == 1


async def test_backfill_skips_drop_without_a_page(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    drop = await create_drop(async_client, auth_token, "Page Without Html")

    async with db_session_maker() as session:
        stored_drop = await session.get(Drop, drop["id"])
        assert stored_drop is not None
        created = await backfill_drop_versions(session, stored_drop)

    assert created is None
    assert await load_versions(db_session_maker, drop["id"]) == []


async def test_delete_drop_removes_its_versions(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token, "Deletable Drop")

    async def fake_generate_landing_page(**_: object) -> str:
        return "<!DOCTYPE html><html><body>generated</body></html>"

    monkeypatch.setattr(routers.drops, "generate_landing_page", fake_generate_landing_page)

    generate_response = await async_client.post(
        f"/drops/{drop['id']}/generate",
        json={"prompt": "Build the page."},
        headers=auth_headers(auth_token),
    )
    assert generate_response.status_code == 200
    assert len(await load_versions(db_session_maker, drop["id"])) == 1

    delete_response = await async_client.delete(
        f"/drops/{drop['id']}",
        headers=auth_headers(auth_token),
    )

    assert delete_response.status_code == 204
    assert await load_versions(db_session_maker, drop["id"]) == []
