from fastapi import APIRouter, FastAPI
import logging

from src.components.db_constants.initializer import (
    ConstantsCreator,
    ConstantsInitializer,
)
from src.components.security.robots import RobotsController

from src.config.swagger import SwaggerConfig

from src.core.container import Container

from src.exceptions.validation import handler
from src.middlewares import allowed_middlewares
from src.routes.base import Router


container = Container()
container.check_dependencies()

app = FastAPI(
    title="Obotaai Console API's",
    container=container,
    middleware=allowed_middlewares,
)

console_service = APIRouter(prefix="/console-service/v1")


Router.register_all_routes(console_service)

app.include_router(console_service)
# app.include_router(console_service, prefix="/service")

# Apply Swagger configuration
SwaggerConfig.get_swagger_config(app)

# add validation exception handler
handler(app)

# add robots.txt router
app.include_router(RobotsController.robot_router)

# Clear root logger handlers to avoid duplicate/default logs
logging.getLogger().handlers.clear()

session_factory = container.db().session


@app.on_event("startup")
async def startup_event():
    print(
        "//////////////////////////// initializing constants... ////////////////////////////"
    )
    await ConstantsCreator.create_constants(session_factory)
    await ConstantsInitializer.initialize_constants(session_factory)
    print(
        "//////////////////////////// Constants initialized. ////////////////////////////"
    )

    from src.components.rbac.startup_validation import (
        ensure_default_admin_role,
        ensure_route_permissions,
        ensure_superadmin_grants,
        validate_route_permissions,
    )

    admin_role_report = await ensure_default_admin_role(session_factory)
    if admin_role_report["created"]:
        print(
            "//////////////////////////// seeded default admin role: {} ////////////////////////////".format(
                admin_role_report["role_id"]
            )
        )

    # Self-seed any new route slugs first (zero-touch deploys), then
    # fail-closed validate as a safety net.
    sync_report = await ensure_route_permissions(session_factory)
    if sync_report["seeded"]:
        print(
            "//////////////////////////// seeded permission slugs: {} ////////////////////////////".format(
                sync_report["seeded"]
            )
        )
    if sync_report["unmapped_warnings"]:
        print(
            "//////////////////////////// WARNING unmapped slugs (internal-only): {} ////////////////////////////".format(
                sync_report["unmapped_warnings"]
            )
        )
    route_slugs = await validate_route_permissions(session_factory)
    print(
        "//////////////////////////// route permissions validated: {} slugs ////////////////////////////".format(
            len(route_slugs)
        )
    )

    # Super admin is defined as "has every permission": re-grant on boot so a
    # permission seeded later is never silently missing for it.
    grant_report = await ensure_superadmin_grants(session_factory)
    if grant_report["granted"]:
        print(
            "//////////////////////////// superadmin grants added: {} ////////////////////////////".format(
                grant_report["granted"]
            )
        )

    try:
        print(
            "//////////////////////////// Firebase disabled (no push services) ////////////////////////////"
        )
    except Exception as e:
        print(f"//////////////////////////// Firebase initialization failed: {e} ////////////////////////////")
