"""Tests for startup permission sync (self-seed + validate)."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.components.rbac import startup_validation as sv


class _SessionCtx:
    def __init__(self, session):
        self._s = session

    async def __aenter__(self):
        return self._s

    async def __aexit__(self, *a):
        return None


def _factory(existing_slugs):
    session = AsyncMock()
    scalars = MagicMock()
    scalars.all.return_value = list(existing_slugs)
    execute_result = MagicMock()
    execute_result.scalars.return_value = scalars
    session.execute = AsyncMock(return_value=execute_result)
    session.add = MagicMock()
    session.commit = AsyncMock()
    factory = MagicMock(return_value=_SessionCtx(session))
    return factory, session


@pytest.mark.asyncio
async def test_ensure_seeds_missing_known_slug():
    slugs = sv.collect_route_slugs()
    assert "console:bulk_create_users" in slugs
    assert "console:generate_api_key" in slugs
    factory, session = _factory(set())
    meta = {
        "console:bulk_create_users": {
            "title": "Bulk Create Users",
            "category": "User",
            "display_text": "Bulk Create Users (User)",
            "is_internal": False,
        }
    }
    with (
        patch.object(
            sv, "collect_route_slugs", return_value={"console:bulk_create_users"}
        ),
        patch.object(sv, "_mapper_metadata", return_value=meta),
    ):
        report = await sv.ensure_route_permissions(factory)
    assert report["seeded"] == ["console:bulk_create_users"]
    assert report["unmapped_warnings"] == []
    added = session.add.call_args[0][0]
    assert added.slug == "console:bulk_create_users"
    assert added.is_internal is False  # mapper flag preserved
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_ensure_unknown_slug_seeds_internal_only_with_warning():
    factory, session = _factory(set())
    with patch.object(
        sv, "collect_route_slugs", return_value={"console:typo_route_xyz"}
    ), patch.object(sv, "_mapper_metadata", return_value={}):
        report = await sv.ensure_route_permissions(factory)
    assert report["seeded"] == ["console:typo_route_xyz"]
    assert report["unmapped_warnings"] == ["console:typo_route_xyz"]
    added = session.add.call_args[0][0]
    assert added.is_internal is True  # fail-closed default


@pytest.mark.asyncio
async def test_ensure_seeds_mapper_slugs_with_no_route():
    """A mapper slug with no route (public onboarding action) still exists."""
    factory, session = _factory(set())
    with patch.object(sv, "collect_route_slugs", return_value=set()), patch.object(
        sv,
        "_mapper_metadata",
        return_value={
            "console:add_partner": {
                "title": "Add Partner",
                "category": "Partner",
                "display_text": "Add Partner (Partner)",
                "is_internal": True,
            }
        },
    ):
        report = await sv.ensure_route_permissions(factory)
    assert report["seeded"] == ["console:add_partner"]
    assert report["unmapped_warnings"] == []


@pytest.mark.asyncio
async def test_ensure_skips_existing_slugs():
    factory, session = _factory({"console:bulk_create_users"})
    with patch.object(
        sv, "collect_route_slugs", return_value={"console:bulk_create_users"}
    ), patch.object(
        sv,
        "_mapper_metadata",
        return_value={
            "console:bulk_create_users": {
                "title": "Bulk Create Users",
                "category": "User",
                "display_text": "x",
                "is_internal": False,
            }
        },
    ):
        report = await sv.ensure_route_permissions(factory)
    assert report["seeded"] == []
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_validate_passes_when_all_present():
    factory, _ = _factory({"console:a"})
    with patch.object(sv, "collect_route_slugs", return_value={"console:a"}):
        assert await sv.validate_route_permissions(factory) == {"console:a"}


@pytest.mark.asyncio
async def test_validate_raises_on_missing():
    factory, _ = _factory(set())
    with patch.object(sv, "collect_route_slugs", return_value={"console:zzz"}):
        with pytest.raises(RuntimeError, match="console:zzz"):
            await sv.validate_route_permissions(factory)


def test_mapper_metadata_includes_literal_bridge_scopes():
    """console-core migration Phase 4: voiceai's API-key scopes are seeded
    as their exact literal strings (NOT console:/obotaai:-prefixed), so
    Principal.has_scope() keeps matching them byte-for-byte."""
    meta = sv._mapper_metadata()
    for slug in ("platform:read", "platform:write", "calls:write", "agents:write", "*"):
        assert slug in meta, f"{slug} missing from mapper metadata"
        assert meta[slug]["is_internal"] is True
    # Never double-prefixed — these are not "obotaai:platform:read" etc.
    assert "obotaai:platform:read" not in meta


def test_catalog_includes_talko_route_slugs_and_product_wildcards(monkeypatch):
    from src.components.auth.permission_mapper import PermissionCategories
    from src.components.rbac.startup_validation import _mapper_metadata

    # Another test module replaces this class attribute; pin it so order does not matter.
    monkeypatch.setattr(PermissionCategories, "TALKO_PERMISSIONS", {"Call Management": [("initiate_call", False)]})
    meta = _mapper_metadata()
    assert "talko:initiate_call" in meta
    assert meta["talko:*"]["is_internal"] is False and meta["obotaai:*"]["is_internal"] is False
    assert "platform:read" in meta  # engine bridge scopes still present
