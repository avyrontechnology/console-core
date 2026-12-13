from src.pub.user_pb2 import (
    UserDetail,
    GetPartnerUserDetailsByHierarchyResponse,
    UserAvailabilityStatus,
    GetUsersAvailabilityStatusResponse,
    UpdateUserRoleResponse,
    DeleteUserResponse,
)
from src.pub.user_pb2_grpc import UserServiceServicer
from dependency_injector.wiring import Provide, inject
from fastapi import Depends
from grpc import StatusCode
from grpc_interceptor.exceptions import GrpcException
from typing import Any, List, Optional
from src.components.common.rpc_uuid import parse_uuid, parse_uuid_list, uuid_list_str, uuid_str
from src.components.partner_config.services import PartnerConfigService
from src.components.rbac.grpc_permission import require_grpc_permission
from src.components.user.errors import UserNotFoundError
from src.components.user.schema import Contrasts
from src.components.user.services import UserService
from src.core.container import Container
from src.exceptions import UserException


class UserServiceGRPC(UserServiceServicer):

    def __init__(self, logger):
        self.__logger = logger

    @inject
    async def GetPartnerUserDetailsByHierarchy(
        self,
        request,
        context,
        user_service: UserService = Depends(Provide[Container.console_service]),
    ):
        partner_id = parse_uuid(request.partner_id, "partner_id")
        role_hierarchy_level = request.role_hierarchy_level

        try:
            self.__logger.info(f"[gRPC]: Attempting to get user details by hierarchy: {role_hierarchy_level}, for partner: {partner_id}")
            users_details = await user_service.get_admin_credentials_by_hierarchy(
                user_hierarchy=role_hierarchy_level, partner_id=partner_id
            )

            response = [
                UserDetail(
                    user_id=uuid_str(user.user_id),
                    email=user.email,
                    name=user.name,
                    role=user.role,
                )
                for user in users_details
            ]

            return GetPartnerUserDetailsByHierarchyResponse(users_details=response)
        except Exception as exc:
            self.__logger.error(f"[gRPC]: Error occurred while get users details by hierarchy: {role_hierarchy_level} for partner: {partner_id}. error: {exc}")
            raise GrpcException(
                details=str(exc),
                status_code=StatusCode.INTERNAL,
            )

    @inject
    async def GetUsersAvailabilityStatus(
        self,
        request,
        context,
        user_service: UserService = Depends(Provide[Container.console_service]),
    ):
        user_ids = parse_uuid_list(request.user_ids, "user_ids")

        try:
            self.__logger.info(f"[gRPC]: Attempting to get current status for user_ids: {uuid_list_str(user_ids)}")
            users_status: List[Any] = await user_service.get_users_availability_status(
                user_ids
            )

            response: List[UserAvailabilityStatus] = [
                UserAvailabilityStatus(
                    user_id=uuid_str(user.user_id),
                    current_status=user.current_status,
                )
                for user in users_status
            ]

            return GetUsersAvailabilityStatusResponse(users_availability_status=response)
        except Exception as exc:
            self.__logger.error(f"[gRPC]: Error occurred while getting current status for user_ids: {uuid_list_str(user_ids)}. error: {exc}")
            raise GrpcException(
                details=str(exc),
                status_code=StatusCode.INTERNAL,
            )

    @inject
    async def UpdateUserRole(
        self,
        request,
        context,
        user_service: UserService = Depends(Provide[Container.console_service]),
        partner_config_service: PartnerConfigService = Depends(
            Provide[Container.partner_config_service]
        ),
    ):
        acting_user_id = parse_uuid(request.acting_user_id, "acting_user_id")
        user_id = parse_uuid(request.user_id, "user_id")
        role_id = parse_uuid(request.role_id, "role_id")

        try:
            self.__logger.info(f"[gRPC]: Attempting to update role for user: {user_id} (acting user: {acting_user_id})")
            current_user = await require_grpc_permission(
                acting_user_id=acting_user_id,
                permission_name="console:update_user",
                user_service=user_service,
                partner_config_service=partner_config_service,
            )
            updated_user = await user_service.update_user(
                user_id=user_id,
                current_user=current_user,
                user_data=Contrasts.UpdateUserData(role_id=role_id),
            )
            return UpdateUserRoleResponse(
                user_id=uuid_str(updated_user.id),
                role_id=uuid_str(updated_user.role_id),
                message="Role updated successfully",
            )
        except GrpcException:
            raise
        except UserNotFoundError as exc:
            self.__logger.error(f"[gRPC]: User not found while updating role for user: {user_id}. error: {exc}")
            raise GrpcException(details=str(exc), status_code=StatusCode.NOT_FOUND)
        except UserException as exc:
            self.__logger.error(f"[gRPC]: Rejected role update for user: {user_id}. error: {exc}")
            raise GrpcException(details=str(exc), status_code=StatusCode.FAILED_PRECONDITION)
        except Exception as exc:
            self.__logger.error(f"[gRPC]: Error occurred while updating role for user: {user_id}. error: {exc}")
            raise GrpcException(details=str(exc), status_code=StatusCode.INTERNAL)

    @inject
    async def DeleteUser(
        self,
        request,
        context,
        user_service: UserService = Depends(Provide[Container.console_service]),
        partner_config_service: PartnerConfigService = Depends(
            Provide[Container.partner_config_service]
        ),
    ):
        acting_user_id = parse_uuid(request.acting_user_id, "acting_user_id")
        user_id = parse_uuid(request.user_id, "user_id")

        try:
            self.__logger.info(f"[gRPC]: Attempting to delete user: {user_id} (acting user: {acting_user_id})")
            await require_grpc_permission(
                acting_user_id=acting_user_id,
                permission_name="console:delete_user",
                user_service=user_service,
                partner_config_service=partner_config_service,
            )
            await user_service.delete_user_by_id(request=None, user_id=user_id)
            return DeleteUserResponse(message="User deleted successfully")
        except GrpcException:
            raise
        except UserNotFoundError as exc:
            self.__logger.error(f"[gRPC]: User not found while deleting user: {user_id}. error: {exc}")
            raise GrpcException(details=str(exc), status_code=StatusCode.NOT_FOUND)
        except UserException as exc:
            self.__logger.error(f"[gRPC]: Rejected delete for user: {user_id}. error: {exc}")
            raise GrpcException(details=str(exc), status_code=StatusCode.FAILED_PRECONDITION)
        except Exception as exc:
            self.__logger.error(f"[gRPC]: Error occurred while deleting user: {user_id}. error: {exc}")
            raise GrpcException(details=str(exc), status_code=StatusCode.INTERNAL)
