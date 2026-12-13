from typing import Any, Dict, Optional
from uuid import UUID

from grpc import StatusCode
from grpc_interceptor.exceptions import GrpcException

from src.components.common.constants import CurrentUserMap
from src.components.partner_config.services import PartnerConfigService
from src.components.rbac.constant import PermissionErrorText
from src.components.user.services import UserService


async def require_grpc_permission(
    *,
    acting_user_id: UUID,
    permission_name: str,
    user_service: UserService,
    partner_config_service: PartnerConfigService,
) -> Dict[str, Any]:
    """Reproduce `rbac.permission_dependency.PermissionDependency`'s core
    check for a gRPC caller, since gRPC requests carry no HTTP `Request`
    for that dependency to read `request.state.user` off of.

    The acting user must hold `permission_name` — resolved the exact same
    way the HTTP layer's `@permission_check` decorator does, via
    `PartnerConfigService.custom_role_permission_check`. Returns the
    resolved `current_user` dict (`user_id`/`partner_id`/
    `role_hierarchy_level`/`email`) so the caller can pass it straight into
    the wrapped service method, which expects that same shape.

    Raises:
        GrpcException: `UNAUTHENTICATED` when `acting_user_id` doesn't
            resolve to a user; `PERMISSION_DENIED` when it does but lacks
            `permission_name`.
    """
    current_user: Optional[Any] = await user_service.get_user_details(acting_user_id)
    if current_user is None:
        raise GrpcException(
            details="Acting user not found", status_code=StatusCode.UNAUTHENTICATED
        )

    permission_list = await partner_config_service.custom_role_permission_check(
        current_user[CurrentUserMap.USER_ID]
    )
    if permission_name not in permission_list:
        raise GrpcException(
            details=PermissionErrorText.PERMISSION_DENIED,
            status_code=StatusCode.PERMISSION_DENIED,
        )

    return dict(current_user)
