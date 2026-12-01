from collections.abc import Awaitable, Callable

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import routers
from app.models import Drop, DropVersion

pytestmark = pytest.mark.asyncio

PAGES = [
    "<!DOCTYPE html><html><body>first page</body></html>",
    "<!DOCTYPE html><html><body>second page</body></html>",
]
PROMPTS = ["Add a dramatic countdown hero.", "Make the hero darker."]


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def drop_payload(name: str = "Versioned Drop") -> dict[str, str]:
    return {
        "name": name,
        "description": "A limited drop built for midnight chaos.",
        "vibe": "streetwear hype",
        "drop_date": "2026-08-01T20:00:00Z",
    }


async def create_drop(async_client: AsyncClient, token: str, name: str = "Versioned Drop") -> dict[str, str]:
    response = await async_client.post(
        "/drops/",
        json=drop_payload(name),
        headers=auth_headers(token),
    )

    assert response.status_code == 201
    return response.json()


async def generate_two_pages(
    async_client: AsyncClient,
    token: str,
    drop_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remaining_pages = iter(PAGES)

    async def fake_generate_landing_page(**_: object) -> str:
        return next(remaining_pages)

    monkeypatch.setattr(routers.drops, "generate_landing_page", fake_generate_landing_page)

    for prompt in PROMPTS:
        response = await async_client.post(
            f"/drops/{drop_id}/generate",
            json={"prompt": prompt},
            headers=auth_headers(token),
        )
        assert response.status_code == 200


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


async def test_list_versions_returns_oldest_first_with_current_on_latest(
    async_client: AsyncClient,
    auth_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    await generate_two_pages(async_client, auth_token, drop["id"], monkeypatch)

    response = await async_client.get(
        f"/drops/{drop['id']}/versions",
        headers=auth_headers(auth_token),
    )

    assert response.status_code == 200
    versions = response.json()
    assert [version["version_number"] for version in versions] == [1, 2]
    assert [version["prompt"] for version in versions] == PROMPTS
    assert [version["is_current"] for version in versions] == [False, True]
    assert [version["is_live"] for version in versions] == [False, False]
    assert all("html" not in version for version in versions)


async def test_list_versions_backfills_a_page_without_versions(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    drop = await create_drop(async_client, auth_token, "Legacy Drop")

    async with db_session_maker() as session:
        stored_drop = await session.get(Drop, drop["id"])
        assert stored_drop is not None
        stored_drop.generated_html = PAGES[0]
        stored_drop.prompt_history = [{"role": "user", "content": "Build the first page."}]
        await session.commit()

    first_response = await async_client.get(
        f"/drops/{drop['id']}/versions",
        headers=auth_headers(auth_token),
    )
    second_response = await async_client.get(
        f"/drops/{drop['id']}/versions",
        headers=auth_headers(auth_token),
    )

    assert first_response.status_code == 200
    versions = first_response.json()
    assert len(versions) == 1
    assert versions[0]["version_number"] == 1
    assert versions[0]["prompt"] == "Build the first page."
    assert versions[0]["is_current"] is True
    assert len(second_response.json()) == 1


async def test_get_version_returns_its_html(
    async_client: AsyncClient,
    auth_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    await generate_two_pages(async_client, auth_token, drop["id"], monkeypatch)

    first_response = await async_client.get(
        f"/drops/{drop['id']}/versions/1",
        headers=auth_headers(auth_token),
    )
    second_response = await async_client.get(
        f"/drops/{drop['id']}/versions/2",
        headers=auth_headers(auth_token),
    )

    assert first_response.status_code == 200
    assert first_response.json()["html"] == PAGES[0]
    assert first_response.json()["is_current"] is False
    assert second_response.status_code == 200
    assert second_response.json()["html"] == PAGES[1]
    assert second_response.json()["is_current"] is True


async def test_unknown_version_number_returns_404(
    async_client: AsyncClient,
    auth_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    await generate_two_pages(async_client, auth_token, drop["id"], monkeypatch)

    response = await async_client.get(
        f"/drops/{drop['id']}/versions/99",
        headers=auth_headers(auth_token),
    )

    assert response.status_code == 404


async def test_versions_of_another_users_drop_return_404(
    async_client: AsyncClient,
    auth_token: str,
    create_user_and_token: Callable[[str, str], Awaitable[str]],
) -> None:
    other_token = await create_user_and_token("other@example.com", "another-secret")
    other_drop = await create_drop(async_client, other_token, "Other Drop")

    list_response = await async_client.get(
        f"/drops/{other_drop['id']}/versions",
        headers=auth_headers(auth_token),
    )
    detail_response = await async_client.get(
        f"/drops/{other_drop['id']}/versions/1",
        headers=auth_headers(auth_token),
    )
    restore_response = await async_client.post(
        f"/drops/{other_drop['id']}/versions/1/restore",
        headers=auth_headers(auth_token),
    )

    assert list_response.status_code == 404
    assert detail_response.status_code == 404
    assert restore_response.status_code == 404


async def test_restore_copies_an_older_version_forward(
    async_client: AsyncClient,
    auth_token: str,
    db_session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    await generate_two_pages(async_client, auth_token, drop["id"], monkeypatch)

    response = await async_client.post(
        f"/drops/{drop['id']}/versions/1/restore",
        headers=auth_headers(auth_token),
    )

    assert response.status_code == 201
    restored = response.json()
    assert restored["version_number"] == 3
    assert restored["html"] == PAGES[0]
    assert restored["prompt"] == PROMPTS[0]
    assert restored["is_current"] is True

    versions = await load_versions(db_session_maker, drop["id"])
    assert [version.version_number for version in versions] == [1, 2, 3]
    assert [version.html for version in versions] == [PAGES[0], PAGES[1], PAGES[0]]
    assert [version.prompt for version in versions] == [PROMPTS[0], PROMPTS[1], PROMPTS[0]]

    async with db_session_maker() as session:
        stored_drop = await session.get(Drop, drop["id"])

    assert stored_drop is not None
    assert stored_drop.generated_html == PAGES[0]

    list_response = await async_client.get(
        f"/drops/{drop['id']}/versions",
        headers=auth_headers(auth_token),
    )
    assert [version["is_current"] for version in list_response.json()] == [False, False, True]


async def test_restore_unknown_version_returns_404(
    async_client: AsyncClient,
    auth_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drop = await create_drop(async_client, auth_token)
    await generate_two_pages(async_client, auth_token, drop["id"], monkeypatch)

    response = await async_client.post(
        f"/drops/{drop['id']}/versions/99/restore",
        headers=auth_headers(auth_token),
    )

    assert response.status_code == 404
