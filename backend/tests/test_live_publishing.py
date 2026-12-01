from collections.abc import Awaitable, Callable

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import routers
from app.models import Drop, DropStatus, DropVersion

pytestmark = pytest.mark.asyncio

PAGES = [
    "<!DOCTYPE html><html><body>first page</body></html>",
    "<!DOCTYPE html><html><body>second page</body></html>",
]
PROMPTS = ["Add a dramatic countdown hero.", "Make the hero darker."]


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def drop_payload(name: str = "Live Drop") -> dict[str, str]:
    return {
        "name": name,
        "description": "A limited drop built for midnight chaos.",
        "vibe": "streetwear hype",
        "drop_date": "2026-08-01T20:00:00Z",
    }


async def create_drop(async_client: AsyncClient, token: str, name: str = "Live Drop") -> dict[str, str]:
    response = await async_client.post(
        "/drops/",
        json=drop_payload(name),
        headers=auth_headers(token),
    )

    assert response.status_code == 201
    return response.json()


def stub_generator(monkeypatch: pytest.MonkeyPatch, pages: list[str]) -> None:
    remaining_pages = iter(pages)

    async def fake_generate_landing_page(**_: object) -> str:
        return next(remaining_pages)

    monkeypatch.setattr(routers.drops, "generate_landing_page", fake_generate_landing_page)


async def generate_pages(
    async_client: AsyncClient,
    token: str,
    drop_id: str,
    prompts: list[str],
) -> None:
    for prompt in prompts:
        response = await async_client.post(
            f"/drops/{drop_id}/generate",
            json={"prompt": prompt},
            headers=auth_headers(token),
        )
        assert response.status_code == 200


async def publish(async_client: AsyncClient, token: str, drop_id: str) -> dict[str, object]:
    response = await async_client.post(
        f"/drops/{drop_id}/publish",
        headers=auth_headers(token),
    )

    assert response.status_code == 200
    return response.json()


async def public_page(async_client: AsyncClient, drop_id: str) -> str:
    response = await async_client.get(f"/public/drops/{drop_id}")

    assert response.status_code == 200
    return response.text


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


async def test_publish_marks_only_the_current_version_live(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    stub_generator(monkeypatch, PAGES)
    await generate_pages(async_client, auth_token, drop["id"], PROMPTS)

    published = await publish(async_client, auth_token, drop["id"])

    assert published["status"] == DropStatus.PUBLISHED.value
    assert published["live_version_number"] == 2

    versions = await load_versions(db_session_maker, drop["id"])
    assert [version.is_live for version in versions] == [False, True]


async def test_generating_after_publish_leaves_the_public_page_unchanged(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    stub_generator(monkeypatch, PAGES)
    await generate_pages(async_client, auth_token, drop["id"], PROMPTS[:1])
    await publish(async_client, auth_token, drop["id"])

    await generate_pages(async_client, auth_token, drop["id"], PROMPTS[1:])

    assert await public_page(async_client, drop["id"]) == PAGES[0]

    versions = await load_versions(db_session_maker, drop["id"])
    assert [version.is_live for version in versions] == [True, False]

    detail = await async_client.get(f"/drops/{drop['id']}", headers=auth_headers(auth_token))
    assert detail.json()["live_version_number"] == 1


async def test_publish_serves_the_newest_version(
    async_client: AsyncClient,
    auth_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    stub_generator(monkeypatch, PAGES)
    await generate_pages(async_client, auth_token, drop["id"], PROMPTS)

    await publish(async_client, auth_token, drop["id"])

    assert await public_page(async_client, drop["id"]) == PAGES[1]


async def test_publishing_a_restored_version_serves_the_restored_page(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    stub_generator(monkeypatch, PAGES)
    await generate_pages(async_client, auth_token, drop["id"], PROMPTS)
    await publish(async_client, auth_token, drop["id"])

    restore_response = await async_client.post(
        f"/drops/{drop['id']}/versions/1/restore",
        headers=auth_headers(auth_token),
    )
    assert restore_response.status_code == 201

    assert await public_page(async_client, drop["id"]) == PAGES[1]

    published = await publish(async_client, auth_token, drop["id"])

    assert published["live_version_number"] == 3
    assert await public_page(async_client, drop["id"]) == PAGES[0]

    versions = await load_versions(db_session_maker, drop["id"])
    assert [version.version_number for version in versions] == [1, 2, 3]
    assert [version.is_live for version in versions] == [False, False, True]


async def test_legacy_published_drop_serves_version_one_and_marks_it_live(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    drop = await create_drop(async_client, auth_token, "Legacy Published Drop")

    async with db_session_maker() as session:
        stored_drop = await session.get(Drop, drop["id"])
        assert stored_drop is not None
        stored_drop.generated_html = PAGES[0]
        stored_drop.prompt_history = [{"role": "user", "content": "Build the first page."}]
        stored_drop.status = DropStatus.PUBLISHED
        await session.commit()

    assert await public_page(async_client, drop["id"]) == PAGES[0]

    versions = await load_versions(db_session_maker, drop["id"])
    assert [version.version_number for version in versions] == [1]
    assert versions[0].is_live is True

    detail = await async_client.get(f"/drops/{drop['id']}", headers=auth_headers(auth_token))
    assert detail.json()["live_version_number"] == 1


async def test_drop_detail_reports_no_live_version_before_publish(
    async_client: AsyncClient,
    auth_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    stub_generator(monkeypatch, PAGES)

    draft_detail = await async_client.get(f"/drops/{drop['id']}", headers=auth_headers(auth_token))
    assert draft_detail.status_code == 200
    assert draft_detail.json()["live_version_number"] is None

    await generate_pages(async_client, auth_token, drop["id"], PROMPTS[:1])

    generated_detail = await async_client.get(
        f"/drops/{drop['id']}",
        headers=auth_headers(auth_token),
    )
    assert generated_detail.json()["live_version_number"] is None


async def test_public_route_still_returns_404_for_a_draft(
    async_client: AsyncClient,
    auth_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    stub_generator(monkeypatch, PAGES)
    await generate_pages(async_client, auth_token, drop["id"], PROMPTS[:1])

    response = await async_client.get(f"/public/drops/{drop['id']}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Published drop not found"}


async def test_live_version_number_is_reported_for_the_owner_only(
    async_client: AsyncClient,
    auth_token: str,
    create_user_and_token: Callable[[str, str], Awaitable[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_token = await create_user_and_token("other-live@example.com", "another-secret")
    drop = await create_drop(async_client, auth_token, "Private Live Drop")
    stub_generator(monkeypatch, PAGES)
    await generate_pages(async_client, auth_token, drop["id"], PROMPTS[:1])
    await publish(async_client, auth_token, drop["id"])

    response = await async_client.get(f"/drops/{drop['id']}", headers=auth_headers(other_token))

    assert response.status_code == 404
