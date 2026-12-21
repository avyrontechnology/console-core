import json

from src.pub.api_key_service_pb2 import (
    GetApiKeyPartnerIdRequest,
    IssueServiceKeyRequest,
    IssueServiceKeyResponse,
    ListServiceKeysRequest,
    ListServiceKeysResponse,
    ServiceKeyInfo,
    RevokeServiceKeyRequest,
    RevokeServiceKeyResponse,
    MirrorApiKeyRequest,
    MirrorApiKeyResponse,
    PartnerApiKeyResponse,
    ValidateApiKeyRequest,
    ValidateApiKeyResponse,
)
from src.pub.api_key_service_pb2_grpc import ApiKeyServiceServicer
from dependency_injector.wiring import Provide, inject
from grpc import StatusCode
from grpc_interceptor.exceptions import GrpcException
from fastapi import Depends
from src.core.container import Container
from src.components.api_key.services import ApiKeyNotFoundError, ApiKeyResponse, ApiKeyService
from src.exceptions import ApiKeyException
from src.components.common.rpc_uuid import parse_uuid, uuid_str


def _epoch_ms(value) -> int:
    """created_at is stored as epoch seconds; the wire format is milliseconds."""
    v = int(value or 0)
    return v * 1000 if 0 < v < 100_000_000_000 else v


class ApiKeyServiceGRPC(ApiKeyServiceServicer):
    def __init__(self, logger):
        self.__logger = logger

    @inject
    async def ValidateApiKey(
        self,
        request: ValidateApiKeyRequest,
        context,
        api_key_service: ApiKeyService = Depends(Provide[Container.api_key_service]),
    ):
        api_key = request.key

        try:
            self.__logger.info(f"[gRPC]: Validating API key: {api_key[:10]}")

            key_details = await api_key_service.validate_api_key(api_key)

            if not key_details:
                self.__logger.warning(f"[gRPC]: Invalid API key: {api_key[:6]}...")
                raise GrpcException(
                    details="Invalid or expired API key.",
                    status_code=StatusCode.UNAUTHENTICATED,
                )

            response = ValidateApiKeyResponse(
                id=uuid_str(key_details.id),
                key=key_details.key,
                partner_id=uuid_str(key_details.partner_id),
                is_active=key_details.is_active,
                scopes=list(key_details.scopes or []),
                user_context=json.dumps(key_details.user_context or {}),
                audiences=list(key_details.audiences or []),
                expires_at=int(key_details.expires_at or 0),
                key_prefix=key_details.key_prefix or "",
            )

            self.__logger.info(f"[gRPC]: Successfully validated API key for partner_id: {key_details.partner_id}")
            return response

        except GrpcException:
            # Already handled custom gRPC exception, just re-raise
            raise
        except Exception as exc:
            self.__logger.error(f"[gRPC]: Error during API key validation: {exc}")
            raise GrpcException(
                details="Internal server error during API key validation.",
                status_code=StatusCode.INTERNAL,
            )


    @inject
    async def GetApiByPartnerId(
        self,
        request: GetApiKeyPartnerIdRequest,
        context,
        api_key_service: ApiKeyService = Depends(Provide[Container.api_key_service]),
    ):
        partner_id = parse_uuid(request.partner_id, "partner_id")

        try:
            self.__logger.info(f"[gRPC]: Fetching API key details for partner_id: {partner_id}")

            key_details: ApiKeyResponse = await api_key_service.get_api_key(partner_id=partner_id)
            
            response = PartnerApiKeyResponse(
                id=uuid_str(key_details.id),
                key=key_details.key,
                description=key_details.description,
                partner_id=uuid_str(key_details.partner_id),
                is_active=key_details.is_active,
            )

            self.__logger.info(
                f"[gRPC]: Retrieved API key for partner_id: {key_details.partner_id}"
            )
            return response
        except ApiKeyNotFoundError:
            raise GrpcException(
                details="API key not found.",
                status_code=StatusCode.NOT_FOUND,
            )
        except Exception as exc:
            self.__logger.error(f"[gRPC]: Error fetching API key: {exc}")
            raise GrpcException(
                details="Internal server error while fetching API key.",
                status_code=StatusCode.INTERNAL,
            )

    @inject
    async def MirrorApiKey(
        self,
        request: MirrorApiKeyRequest,
        context,
        api_key_service: ApiKeyService = Depends(Provide[Container.api_key_service]),
    ):
        """Engine -> console-core registry sync. Only ever touches source="engine" rows."""
        try:
            partner_id = parse_uuid(request.partner_id, "partner_id") if request.partner_id else None
            found = await api_key_service.mirror_engine_key(
                action=request.action,
                external_id=request.external_id,
                partner_id=partner_id,
                name=request.name or None,
                prefix=request.prefix or None,
                scopes=list(request.scopes),
                expires_at=request.expires_at or None,
            )
            self.__logger.info(f"[gRPC]: MirrorApiKey action={request.action} external_id={request.external_id}")
            return MirrorApiKeyResponse(ok=True, found=bool(found))
        except ApiKeyException as exc:
            raise GrpcException(details=str(exc), status_code=StatusCode.INVALID_ARGUMENT)
        except GrpcException:
            raise
        except Exception as exc:
            self.__logger.error(f"[gRPC]: MirrorApiKey failed: {exc}")
            raise GrpcException(details="Internal server error mirroring API key.", status_code=StatusCode.INTERNAL)


    @inject
    async def IssueServiceKey(
        self,
        request: IssueServiceKeyRequest,
        context,
        api_key_service: ApiKeyService = Depends(Provide[Container.api_key_service]),
    ):
        try:
            issued = await api_key_service.issue_service_key(
                issuer_secret=request.issuer_secret,
                partner_id=parse_uuid(request.partner_id, "partner_id") if request.partner_id else None,
                user_email=request.user_email or None,
                user_id=parse_uuid(request.user_id, "user_id") if request.user_id else None,
                description=request.description or None,
                scopes=list(request.scopes),
                audiences=list(request.audiences),
                expires_at=request.expires_at or None,
            )
            self.__logger.info(f"[gRPC]: IssueServiceKey partner_id={request.partner_id} key_id={issued.id}")
            return IssueServiceKeyResponse(key_id=str(issued.id), key=issued.key, key_prefix=issued.key_prefix or "", partner_id=str(issued.partner_id))
        except ApiKeyException as exc:
            code = StatusCode.PERMISSION_DENIED if "not permitted" in str(exc) else StatusCode.INVALID_ARGUMENT
            raise GrpcException(details=str(exc), status_code=code)
        except GrpcException:
            raise
        except Exception as exc:
            self.__logger.error(f"[gRPC]: IssueServiceKey failed: {type(exc).__name__}")
            raise GrpcException(details="Internal server error issuing API key.", status_code=StatusCode.INTERNAL)

    @inject
    async def RevokeServiceKey(
        self,
        request: RevokeServiceKeyRequest,
        context,
        api_key_service: ApiKeyService = Depends(Provide[Container.api_key_service]),
    ):
        try:
            revoked = await api_key_service.revoke_service_key(
                issuer_secret=request.issuer_secret,
                partner_id=parse_uuid(request.partner_id, "partner_id") if request.partner_id else None,
                user_email=request.user_email or None,
                user_id=parse_uuid(request.user_id, "user_id") if request.user_id else None,
                key_id=parse_uuid(request.key_id, "key_id"),
            )
            return RevokeServiceKeyResponse(revoked=revoked)
        except ApiKeyException as exc:
            code = StatusCode.PERMISSION_DENIED if "not permitted" in str(exc) else StatusCode.INVALID_ARGUMENT
            raise GrpcException(details=str(exc), status_code=code)
        except GrpcException:
            raise
        except Exception as exc:
            self.__logger.error(f"[gRPC]: RevokeServiceKey failed: {type(exc).__name__}")
            raise GrpcException(details="Internal server error revoking API key.", status_code=StatusCode.INTERNAL)

    @inject
    async def ListServiceKeys(
        self,
        request: ListServiceKeysRequest,
        context,
        api_key_service: ApiKeyService = Depends(Provide[Container.api_key_service]),
    ):
        try:
            keys = await api_key_service.list_service_keys(
                issuer_secret=request.issuer_secret,
                partner_id=parse_uuid(request.partner_id, "partner_id") if request.partner_id else None,
                user_email=request.user_email or None,
                user_id=parse_uuid(request.user_id, "user_id") if request.user_id else None,
            )
            return ListServiceKeysResponse(
                keys=[
                    ServiceKeyInfo(
                        key_id=str(k.id),
                        description=k.description or "",
                        key_prefix=k.key_prefix or "",
                        scopes=list(k.scopes or []),
                        audiences=list(k.audiences or []),
                        expires_at=int(k.expires_at or 0),
                        created_at=_epoch_ms(k.created_at),
                    )
                    for k in keys
                ]
            )
        except ApiKeyException as exc:
            code = StatusCode.PERMISSION_DENIED if "not permitted" in str(exc) else StatusCode.NOT_FOUND
            raise GrpcException(details=str(exc), status_code=code)
        except GrpcException:
            raise
        except Exception as exc:
            self.__logger.error(f"[gRPC]: ListServiceKeys failed: {type(exc).__name__}")
            raise GrpcException(details="Internal server error listing API keys.", status_code=StatusCode.INTERNAL)
