"""One-time setup: global "Agent" (employee) role, seeded from Viewer.

Creates a new system default role (partner_id NULL, so every partner sees
it) named "Agent"/slug "agent", placed one hierarchy step below Viewer, and
copies Viewer's current DefaultRolePermission baseline onto it 1:1 so it
starts read-only like Viewer and can be adjusted from there in the Roles UI.

Usage:
    POSTGRES_* envs must point at the target DB (same as the running app).

Safe to re-run: if the role already exists, its permissions are
re-synced to Viewer's current set rather than creating a duplicate role.
"""
import asyncio
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select  # noqa: E402

from src.components.auth.models import Role  # noqa: E402
from src.components.default_role_permission.models import DefaultRolePermission  # noqa: E402
from src.core.db import DatabaseSessionManager  # noqa: E402
from src.core.environment import ENV  # noqa: E402

AGENT_ROLE_NAME = "Agent"
AGENT_ROLE_SLUG = "agent"
VIEWER_ROLE_SLUG = "viewer"


async def main() -> None:
    from src.core.app_env import AppEnvironment

    url = "postgresql+asyncpg://{user}:{password}@{host}:{port}/{db}{ssl}".format(
        user=ENV.POSTGRES_USER,
        password=ENV.POSTGRES_PASSWORD,
        host=ENV.POSTGRES_HOST,
        port=ENV.POSTGRES_PORT,
        db=ENV.POSTGRES_DB,
        ssl=(
            "?ssl=require"
            if ENV.ENVIRONMENT != AppEnvironment.AllowedEnvs.Local.value
            else ""
        ),
    )
    mgr = DatabaseSessionManager(url)
    async with mgr.session() as session:
        viewer = (
            await session.execute(
                select(Role).where(
                    Role.slug == VIEWER_ROLE_SLUG, Role.partner_id.is_(None)
                )
            )
        ).scalars().first()
        if viewer is None:
            print("Viewer role not found; aborting.")
            sys.exit(1)
        print(f"Viewer role id={viewer.id} hierarchy={viewer.hierarchy} data_scope={viewer.data_scope}")

        agent = (
            await session.execute(
                select(Role).where(
                    Role.slug == AGENT_ROLE_SLUG, Role.partner_id.is_(None)
                )
            )
        ).scalars().first()
        if agent is None:
            agent = Role(
                id=uuid.uuid4(),
                name=AGENT_ROLE_NAME,
                slug=AGENT_ROLE_SLUG,
                hierarchy=viewer.hierarchy + 1,
                partner_id=None,
                data_scope=viewer.data_scope,
                description="Standard employee / agent role, seeded from Viewer.",
                is_internal=False,
                is_active=True,
                is_deleted=False,
            )
            session.add(agent)
            await session.flush()
            print(f"Created role {AGENT_ROLE_NAME} id={agent.id} hierarchy={agent.hierarchy}")
        else:
            print(f"Role exists id={agent.id} slug={agent.slug} hierarchy={agent.hierarchy}")

        viewer_perm_ids = (
            await session.execute(
                select(DefaultRolePermission.permission_id).where(
                    DefaultRolePermission.role_id == viewer.id
                )
            )
        ).scalars().all()
        print(f"Viewer has {len(viewer_perm_ids)} default permissions")

        existing_agent_perm_ids = set(
            (
                await session.execute(
                    select(DefaultRolePermission.permission_id).where(
                        DefaultRolePermission.role_id == agent.id
                    )
                )
            ).scalars().all()
        )

        added = 0
        for permission_id in viewer_perm_ids:
            if permission_id in existing_agent_perm_ids:
                continue
            session.add(
                DefaultRolePermission(
                    id=uuid.uuid4(),
                    role_id=agent.id,
                    permission_id=permission_id,
                )
            )
            added += 1
        await session.flush()
        print(f"Added {added} permission(s) to Agent (already had {len(existing_agent_perm_ids)})")
        await session.commit()
    print("Done.")


if __name__ == "__main__":
    asyncio.run(main())
