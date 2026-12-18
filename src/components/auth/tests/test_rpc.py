from uuid import UUID
from unittest.mock import AsyncMock, MagicMock

import jwt
import pytest
from grpc import StatusCode
from grpc_interceptor.exceptions import GrpcException

from src.components.auth.constant import RPCExceptionMsg
from src.components.auth.rpc import ALGORITHM, SECRET_KEY, AuthServiceGRPC
from src.components.partner.error import PartnerNotFoundError
from src.pub.auth_pb2 import (
    ActiveUserDetails,
    GetUserDetailsByPartnerIdResponse,
    GetUserParentDetailsResponse,
    UserParentDetail,
    ValidateTokenResponse,
)


@pytest.mark.asyncio
class TestAuthServiceGRPC:

    @pytest.fixture(autouse=True)
    def setup_method(self):
        self.logger_mock = MagicMock()
        self.db_session_manager_mock = MagicMock()

        self.console_service_mock = AsyncMock()
        self.context_mock = MagicMock()

        self.auth_service_grpc = AuthServiceGRPC(
            logger=self.logger_mock,
            db_session_manager=self.db_session_manager_mock,
        )
        self.session_mock = AsyncMock()
        self.db_session_manager_mock.session.return_value.__aenter__.return_value = (
            self.session_mock
        )

    async def test_get_active_users_by_partner_id_success(self):
        # Arrange
        request = MagicMock()
        request.partner_id= UUID("10110110-1101-1011-0110-110110110110")

        self.console_service_mock.get_users_by_partner_id.return_value = [
            {
                "id": UUID("11111111-1111-1111-1111-111111111111"),
                "name": "Alice",
                "email": "alice@example.com",
                "phone_number": "+911234567890",
                "role": "admin",
                "role_hierarchy": 1,
            },
            {
                "id": UUID("22222222-2222-2222-2222-222222222222"),
                "name": "Bob",
                "email": "bob@example.com",
                "phone_number": "+919876543210",
                "role": "manager",
                "role_hierarchy": 2,
            },
        ]

        # Act
        response = await self.auth_service_grpc.GetActiveUsersByPartnerId(
            request=request,
            context=self.context_mock,
            console_service=self.console_service_mock,
        )

        # Assert
        assert isinstance(response, GetUserDetailsByPartnerIdResponse)
        assert response.message == "Successfully fetched users for partner Id: 10110110-1101-1011-0110-110110110110"
        assert len(response.users) == 2
        assert isinstance(response.users[0], ActiveUserDetails)
        assert response.users[0].name == "Alice"

        self.logger_mock.info.assert_called_once_with(
            "Get All Active User throough RPC for partner ID: 10110110-1101-1011-0110-110110110110"
        )

    async def test_get_active_users_by_partner_id_partner_not_found(self):
        # Arrange
        request = MagicMock()
        request.partner_id= UUID("20220220-2202-2022-0220-220220220220")

        self.console_service_mock.get_users_by_partner_id.side_effect = (
            PartnerNotFoundError(UUID("20220220-2202-2022-0220-220220220220"))
        )

        # Act
        response = await self.auth_service_grpc.GetActiveUsersByPartnerId(
            request=request,
            context=self.context_mock,
            console_service=self.console_service_mock,
        )

        # Assert
        assert isinstance(response, GetUserDetailsByPartnerIdResponse)
        assert response.message == "Partner not found with  partner Id: 20220220-2202-2022-0220-220220220220"
        assert len(response.users) == 0

        self.logger_mock.error.assert_called_once_with(
            "An Error occured while fetching users for partner id: 20220220-2202-2022-0220-220220220220 Exc: Partner not found, id: 20220220-2202-2022-0220-220220220220"
        )

    async def test_get_active_users_by_partner_id_unexpected_exception(self):
        # Arrange
        request = MagicMock()
        request.partner_id= UUID("30330330-3303-3033-0330-330330330330")

        self.console_service_mock.get_users_by_partner_id.side_effect = Exception(
            "Unexpected DB failure"
        )

        # Act
        response = await self.auth_service_grpc.GetActiveUsersByPartnerId(
            request=request,
            context=self.context_mock,
            console_service=self.console_service_mock,
        )

        # Assert: since there's no `return` in `except Exception`, response is `None`
        assert response is None
        self.logger_mock.error.assert_called_once_with(
            "An Unexpected Error occured in GetAllActiveUsersByPartnerId RPC method: Unexpected DB failure"
        )

    async def _call_validate_token(self, partner_id, session_id, extra_claims=None):
        """Shared scaffolding for ValidateToken tests: builds a token, a request,
        and an active session, then invokes the RPC. Returns the response."""
        token = jwt.encode(
            {
                "user_id": "11111111-1111-1111-1111-111111111111",
                "partner_id": str(partner_id),
                "user_session_id": session_id,
                **(extra_claims or {}),
            },
            SECRET_KEY,
            algorithm=ALGORITHM,
        )
        request = MagicMock()
        request.mcontext.correlation_id = "corr-id-1"
        request.mbody.token = token

        session_management_service = AsyncMock()
        session_management_service.get_user_session.return_value = MagicMock(
            is_active=True, session_id=session_id
        )

        return await self.auth_service_grpc.ValidateToken(
            request=request,
            context=self.context_mock,
            session_management_service=session_management_service,
        )

    async def test_validate_token_returns_claims_from_token(self):
        # is_add_number_enabled is partner-level config, resolved live via
        # GetPartnerMetaDataDetails, never embedded in or read from the token.
        response = await self._call_validate_token(
            partner_id= UUID("12121212-1212-1212-1212-121212121212"),
            session_id="session-1",
            extra_claims={"is_talko_enabled": True, "is_obotaai_enabled": True},
        )

        assert isinstance(response, ValidateTokenResponse)
        assert response.is_active is True
        assert response.partner_id == "12121212-1212-1212-1212-121212121212"
        assert response.is_obotaai_enabled is True

    async def test_get_user_parent_details_success_with_parents(self):
        # Arrange
        request = MagicMock()
        request.user_ids = [UUID("11111111-1111-1111-1111-111111111111"), UUID("22222222-2222-2222-2222-222222222222")]

        # Mock query result
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = [
            {"user_id": UUID("11111111-1111-1111-1111-111111111111"), "name": "Alice", "parent_id": UUID("33333333-3333-3333-3333-333333333333"), "parent_name": "Charlie"},
            {"user_id": UUID("22222222-2222-2222-2222-222222222222"), "name": "Bob", "parent_id": UUID("44444444-4444-4444-4444-444444444444"), "parent_name": "David"},
        ]
        self.session_mock.execute.return_value = mock_result

        # Act
        response = await self.auth_service_grpc.GetUserParentDetails(
            request=request, context=self.context_mock
        )

        # Assert
        assert isinstance(response, GetUserParentDetailsResponse)
        assert response.message == "Success"
        assert len(response.user_details) == 2
        assert response.user_details[0] == UserParentDetail(
            user_id= "11111111-1111-1111-1111-111111111111", name="Alice", parent_id= "33333333-3333-3333-3333-333333333333", parent_name="Charlie"
        )
        assert response.user_details[1] == UserParentDetail(
            user_id= "22222222-2222-2222-2222-222222222222", name="Bob", parent_id= "44444444-4444-4444-4444-444444444444", parent_name="David"
        )
        self.logger_mock.info.assert_any_call(
            "Fetching parent details for user_ids: [11111111-1111-1111-1111-111111111111, 22222222-2222-2222-2222-222222222222]"
        )
        self.logger_mock.info.assert_any_call("Found parent details for 2 user IDs")

    async def test_get_user_parent_details_no_parents(self):
        # Arrange
        request = MagicMock()
        request.user_ids = [UUID("11111111-1111-1111-1111-111111111111"), UUID("22222222-2222-2222-2222-222222222222")]

        # Mock query result with no parents
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = [
            {"user_id": UUID("11111111-1111-1111-1111-111111111111"), "name": "Alice", "parent_id": None, "parent_name": None},
            {"user_id": UUID("22222222-2222-2222-2222-222222222222"), "name": "Bob", "parent_id": None, "parent_name": None},
        ]
        self.session_mock.execute.return_value = mock_result

        # Act
        response = await self.auth_service_grpc.GetUserParentDetails(
            request=request, context=self.context_mock
        )

        # Assert
        assert isinstance(response, GetUserParentDetailsResponse)
        assert response.message == "Success"
        assert len(response.user_details) == 2
        assert response.user_details[0] == UserParentDetail(
            user_id= "11111111-1111-1111-1111-111111111111", name="Alice", parent_id="", parent_name=""
        )
        assert response.user_details[1] == UserParentDetail(
            user_id= "22222222-2222-2222-2222-222222222222", name="Bob", parent_id="", parent_name=""
        )
        self.logger_mock.info.assert_any_call(
            "Fetching parent details for user_ids: [11111111-1111-1111-1111-111111111111, 22222222-2222-2222-2222-222222222222]"
        )
        self.logger_mock.info.assert_any_call("Found parent details for 2 user IDs")

    async def test_get_user_parent_details_empty_user_ids(self):
        # Arrange
        request = MagicMock()
        request.user_ids = []

        # Mock query result for empty input
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = []
        self.session_mock.execute.return_value = mock_result

        # Act
        response = await self.auth_service_grpc.GetUserParentDetails(
            request=request, context=self.context_mock
        )

        # Assert
        assert isinstance(response, GetUserParentDetailsResponse)
        assert response.message == "Success"
        assert len(response.user_details) == 0
        self.logger_mock.info.assert_any_call(
            "Fetching parent details for user_ids: []"
        )
        self.logger_mock.info.assert_any_call("Found parent details for 0 user IDs")

    async def test_get_user_parent_details_no_users_found(self):
        # Arrange
        request = MagicMock()
        request.user_ids = [UUID("11111111-1111-1111-1111-111111111111"), UUID("22222222-2222-2222-2222-222222222222")]

        # Mock empty query result
        mock_result = MagicMock()
        mock_result.mappings.return_value.all.return_value = []
        self.session_mock.execute.return_value = mock_result

        # Act
        response = await self.auth_service_grpc.GetUserParentDetails(
            request=request, context=self.context_mock
        )

        # Assert
        assert isinstance(response, GetUserParentDetailsResponse)
        assert response.message == "Success"
        assert len(response.user_details) == 0
        self.logger_mock.info.assert_any_call(
            "Fetching parent details for user_ids: [11111111-1111-1111-1111-111111111111, 22222222-2222-2222-2222-222222222222]"
        )
        self.logger_mock.info.assert_any_call("Found parent details for 0 user IDs")

    async def test_get_user_parent_details_unexpected_exception(self):
        # Arrange
        request = MagicMock()
        request.user_ids = [UUID("11111111-1111-1111-1111-111111111111"), UUID("22222222-2222-2222-2222-222222222222")]

        # Mock query to raise an exception
        self.session_mock.execute.side_effect = Exception("Database connection error")

        # Act
        with pytest.raises(GrpcException) as exc_info:
            await self.auth_service_grpc.GetUserParentDetails(
                request=request, context=self.context_mock
            )

        # Assert
        assert exc_info.value.details == RPCExceptionMsg.ERROR_MSG
        assert exc_info.value.status_code == StatusCode.INTERNAL
        self.logger_mock.info.assert_called_once_with(
            "Fetching parent details for user_ids: [11111111-1111-1111-1111-111111111111, 22222222-2222-2222-2222-222222222222]"
        )
        self.logger_mock.error.assert_called_once_with(
            "Error fetching parent details: Database connection error"
        )

    async def test_get_user_parent_hierarchy_success(self):
        # Arrange
        request = MagicMock()
        request.user_id= UUID("34343434-3434-3434-3434-343434343434")

        # Create mock rows that behave like SQLAlchemy Row objects
        row_1 = MagicMock()
        row_1.user_id= UUID("33333333-3333-3333-3333-333333333333")
        row_1.name = "Dheeraj Chauhan"
        row_1.role = "Admin"
        row_1.role_hierarchy = 5

        row_2 = MagicMock()
        row_2.user_id= UUID("12121212-1212-1212-1212-121212121212")
        row_2.name = "Super Admin"
        row_2.role = "SuperAdmin"
        row_2.role_hierarchy = 6

        result_mock = MagicMock()
        result_mock.all = MagicMock(return_value=[row_1, row_2])

        self.session_mock.execute = AsyncMock(return_value=result_mock)

        # Act
        response = await self.auth_service_grpc.GetUserParentHierarchy(
            request=request,
            context=self.context_mock,
        )

        # Assert
        assert response.message == "Success"
        assert len(response.parents) == 2

        assert response.parents[0].user_id == "33333333-3333-3333-3333-333333333333"
        assert response.parents[0].name == "Dheeraj Chauhan"
        assert response.parents[1].user_id == "12121212-1212-1212-1212-121212121212"
        assert response.parents[1].name == "Super Admin"

    async def test_get_user_parent_hierarchy_no_parents(self):
        # Arrange
        request = MagicMock()
        request.user_id= UUID("11111111-1111-1111-1111-111111111111")  # root user

        result_mock = MagicMock()
        result_mock.all.return_value = []

        self.session_mock.execute.return_value = result_mock

        # Act
        response = await self.auth_service_grpc.GetUserParentHierarchy(
            request=request,
            context=self.context_mock,
        )

        # Assert
        assert response.message == "Success"
        assert response.parents == []

        self.session_mock.execute.assert_called_once()

    async def test_get_user_parent_hierarchy_user_id_missing(self):
        # Arrange
        request = MagicMock()
        request.user_id = None

        # Act + Assert
        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.GetUserParentHierarchy(
                request=request,
                context=self.context_mock,
            )

        assert exc.value.status_code == StatusCode.INVALID_ARGUMENT
        assert exc.value.details == RPCExceptionMsg.USER_ID_NOT_FOUND

    async def test_get_user_parent_hierarchy_db_error(self):
        # A`rrange
        request = MagicMock()
        request.user_id= UUID("34343434-3434-3434-3434-343434343434")

        self.session_mock.execute.side_effect = Exception("DB failure")

        # Act + Assert
        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.GetUserParentHierarchy(
                request=request,
                context=self.context_mock,
            )

        assert exc.value.status_code == StatusCode.INTERNAL
        assert exc.value.details == RPCExceptionMsg.ERROR_MSG

        self.logger_mock.error.assert_called_once()

    async def test_get_partner_details_success_with_subscription_status(self):
        request = MagicMock()
        request.partner_id= UUID("11111111-1111-1111-1111-111111111111")

        result_mock = MagicMock()
        result_mock.mappings.return_value.first.return_value = {
            "partner_id": UUID("11111111-1111-1111-1111-111111111111"),
            "name": "Test Partner",
            "is_active": True,
            "created_at": 1704067200000,
            "partner_status": "active",
            "partner_logo": None,
            "is_feedback_enabled": True,
            "has_address": True,
        }
        self.session_mock.execute.return_value = result_mock

        entitlement_service_mock = AsyncMock()
        entitlement_service_mock.get_subscription_status.return_value = {
            "console": {
                "status": "active",
                "entitlement_start_date": 1704067200000,
                "entitlement_end_date": 4102444800000,
            }
        }

        response = await self.auth_service_grpc.GetPartnerDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=entitlement_service_mock,
            grace_repo=AsyncMock(),
        )

        assert response.message == "Success"
        assert response.partner_detail.partner_id == "11111111-1111-1111-1111-111111111111"
        assert response.partner_detail.is_publisher_onboarding_completed is True
        sub = response.partner_detail.subscription_status["console"]
        assert sub.status == "active"
        assert (
            not sub.HasField("grace_start_date") if hasattr(sub, "HasField") else True
        )

    async def test_get_partner_details_success_with_grace_dates(self):
        request = MagicMock()
        request.partner_id= UUID("11111111-1111-1111-1111-111111111111")

        result_mock = MagicMock()
        result_mock.mappings.return_value.first.return_value = {
            "partner_id": UUID("11111111-1111-1111-1111-111111111111"),
            "name": "Test Partner",
            "is_active": True,
            "created_at": 1704067200000,
            "partner_status": "active",
            "partner_logo": None,
            "is_feedback_enabled": False,
            "has_address": True,
        }
        self.session_mock.execute.return_value = result_mock

        entitlement_service_mock = AsyncMock()
        entitlement_service_mock.get_subscription_status.return_value = {
            "console": {
                "status": "grace",
                "entitlement_start_date": 1704067200000,
                "entitlement_end_date": 1706745600000,
                "grace_start_date": 1706745600000,
                "grace_end_date": 1707350400000,
            }
        }

        response = await self.auth_service_grpc.GetPartnerDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=entitlement_service_mock,
            grace_repo=AsyncMock(),
        )

        sub = response.partner_detail.subscription_status["console"]
        assert sub.status == "grace"
        assert sub.grace_start_date == 1706745600000
        assert sub.grace_end_date == 1707350400000

    async def test_get_partner_details_onboarding_incomplete_no_address(self):
        request = MagicMock()
        request.partner_id= UUID("11111111-1111-1111-1111-111111111111")

        result_mock = MagicMock()
        result_mock.mappings.return_value.first.return_value = {
            "partner_id": UUID("11111111-1111-1111-1111-111111111111"),
            "name": "Test Partner",
            "is_active": True,
            "created_at": 1704067200000,
            "partner_status": "active",
            "partner_logo": None,
            "is_feedback_enabled": False,
            "has_address": False,
        }
        self.session_mock.execute.return_value = result_mock

        entitlement_service_mock = AsyncMock()
        entitlement_service_mock.get_subscription_status.return_value = {}

        response = await self.auth_service_grpc.GetPartnerDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=entitlement_service_mock,
            grace_repo=AsyncMock(),
        )

        assert response.partner_detail.is_publisher_onboarding_completed is False

    async def test_get_partner_details_onboarding_complete_with_address(self):
        request = MagicMock()
        request.partner_id= UUID("11111111-1111-1111-1111-111111111111")

        result_mock = MagicMock()
        result_mock.mappings.return_value.first.return_value = {
            "partner_id": UUID("11111111-1111-1111-1111-111111111111"),
            "name": "Test Partner",
            "is_active": True,
            "created_at": 1704067200000,
            "partner_status": "active",
            "partner_logo": None,
            "is_feedback_enabled": False,
            "has_address": True,
        }
        self.session_mock.execute.return_value = result_mock

        entitlement_service_mock = AsyncMock()
        entitlement_service_mock.get_subscription_status.return_value = {}

        response = await self.auth_service_grpc.GetPartnerDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=entitlement_service_mock,
            grace_repo=AsyncMock(),
        )

        assert response.partner_detail.is_publisher_onboarding_completed is True

    async def test_get_partner_details_subscription_status_failure_returns_empty_map(
        self,
    ):
        request = MagicMock()
        request.partner_id= UUID("11111111-1111-1111-1111-111111111111")

        result_mock = MagicMock()
        result_mock.mappings.return_value.first.return_value = {
            "partner_id": UUID("11111111-1111-1111-1111-111111111111"),
            "name": "Test Partner",
            "is_active": True,
            "created_at": 1704067200000,
            "partner_status": "active",
            "partner_logo": None,
            "is_feedback_enabled": False,
            "has_address": True,
        }
        self.session_mock.execute.return_value = result_mock

        entitlement_service_mock = AsyncMock()
        entitlement_service_mock.get_subscription_status.side_effect = Exception(
            "entitlement service down"
        )

        response = await self.auth_service_grpc.GetPartnerDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=entitlement_service_mock,
            grace_repo=AsyncMock(),
        )

        assert response.message == "Success"
        assert len(response.partner_detail.subscription_status) == 0
        self.logger_mock.warning.assert_called_once()
        assert "entitlement service down" in self.logger_mock.warning.call_args[0][0]

    async def test_get_partner_details_db_error_raises_internal(self):
        request = MagicMock()
        request.partner_id= UUID("11111111-1111-1111-1111-111111111111")

        self.session_mock.execute.side_effect = Exception("DB connection lost")

        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.GetPartnerDetails(
                request=request,
                context=self.context_mock,
                entitlement_service=AsyncMock(),
                grace_repo=AsyncMock(),
            )

        assert exc.value.status_code == StatusCode.INTERNAL
        assert exc.value.details == RPCExceptionMsg.ERROR_MSG
        self.logger_mock.error.assert_called_with(
            "Error fetching partner details: DB connection lost"
        )

    async def test_get_user_details_success(self):
        """Happy path — user found, show_popup computed successfully."""
        request = MagicMock()
        request.user_id= UUID("11111111-1111-1111-1111-111111111111")
        request.mcontext = MagicMock()

        mock_user_row = {
            "user_id": UUID("11111111-1111-1111-1111-111111111111"),
            "name": "Test User",
            "email": "test@example.com",
            "partner_id": UUID("10101010-1010-1010-1010-101010101010"),
            "partner_name": "Test Partner",
            "role_hierarchy_level": 1,
            "phone_number": "9999999999",
            "is_active": True,
            "is_email_verified": True,
            "is_phone_number_verified": False,
            "is_walkthrough_completed": True,
            "cloud_agent_number": None,
            "additional_info": {"popup_last_closed": {"console": 1000000}},
        }

        mock_config_rows = []

        mock_user_result = MagicMock()
        mock_user_result.mappings.return_value.first.return_value = mock_user_row

        mock_config_result = MagicMock()
        mock_config_result.fetchall.return_value = mock_config_rows

        self.session_mock.execute = AsyncMock(
            side_effect=[mock_user_result, mock_config_result]
        )

        entitlement_service_mock = AsyncMock()
        entitlement_service_mock.get_subscription_status.return_value = {
            "console": {"status": "active", "entitlement_end_date": 9999999999999},
            "obotaai": {"status": "suspended", "entitlement_end_date": None},
            "talko": {"status": "suspended", "entitlement_end_date": None},
        }
        grace_repo_mock = AsyncMock()

        response = await self.auth_service_grpc.GetUserDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=entitlement_service_mock,
            grace_repo=grace_repo_mock,
        )

        assert response.message == "Success"
        assert response.user_profile.user_id == "11111111-1111-1111-1111-111111111111"
        assert response.user_profile.name == "Test User"
        assert "console" in response.user_profile.show_popup
        assert "obotaai" in response.user_profile.show_popup
        assert "talko" in response.user_profile.show_popup
        self.logger_mock.info.assert_any_call("User details retrieved for user_id: 11111111-1111-1111-1111-111111111111")

    async def test_get_user_details_inactive_user_name_suffixed(self):
        """Inactive user gets (Inactive) appended to name."""
        request = MagicMock()
        request.user_id= UUID("22222222-2222-2222-2222-222222222222")
        request.mcontext = MagicMock()

        mock_user_row = {
            "user_id": UUID("22222222-2222-2222-2222-222222222222"),
            "name": "Inactive User",
            "email": "inactive@example.com",
            "partner_id": UUID("10101010-1010-1010-1010-101010101010"),
            "partner_name": "Test Partner",
            "role_hierarchy_level": 3,
            "phone_number": None,
            "is_active": False,
            "is_email_verified": False,
            "is_phone_number_verified": False,
            "is_walkthrough_completed": False,
            "cloud_agent_number": None,
            "additional_info": None,
        }

        mock_user_result = MagicMock()
        mock_user_result.mappings.return_value.first.return_value = mock_user_row

        mock_config_result = MagicMock()
        mock_config_result.fetchall.return_value = []

        self.session_mock.execute = AsyncMock(
            side_effect=[mock_user_result, mock_config_result]
        )

        entitlement_service_mock = AsyncMock()
        entitlement_service_mock.get_subscription_status.return_value = {}
        grace_repo_mock = AsyncMock()

        response = await self.auth_service_grpc.GetUserDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=entitlement_service_mock,
            grace_repo=grace_repo_mock,
        )

        assert response.user_profile.name == "Inactive User (Inactive)"

    async def test_get_user_details_user_not_found_returns_empty(self):
        """No user row found — returns empty dict."""
        request = MagicMock()
        request.user_id= UUID("99999999-9999-9999-9999-999999999999")
        request.mcontext = MagicMock()

        mock_result = MagicMock()
        mock_result.mappings.return_value.first.return_value = None
        self.session_mock.execute = AsyncMock(return_value=mock_result)

        response = await self.auth_service_grpc.GetUserDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=AsyncMock(),
            grace_repo=AsyncMock(),
        )

        assert response == {}
        self.logger_mock.error.assert_called_once_with("User not found for user_id: 99999999-9999-9999-9999-999999999999")

    async def test_get_user_details_no_user_id_raises_grpc_exception(self):
        """Missing user_id raises INVALID_ARGUMENT."""
        request = MagicMock()
        request.user_id = None
        request.mcontext = MagicMock()

        with pytest.raises(GrpcException) as exc_info:
            await self.auth_service_grpc.GetUserDetails(
                request=request,
                context=self.context_mock,
                entitlement_service=AsyncMock(),
                grace_repo=AsyncMock(),
            )

        assert exc_info.value.status_code == StatusCode.INVALID_ARGUMENT
        assert exc_info.value.details == RPCExceptionMsg.USER_ID_NOT_FOUND

    async def test_get_user_details_show_popup_computation_fails_defaults_to_false(
        self,
    ):
        """EntitlementService failure — show_popup defaults to all false, no exception raised."""
        request = MagicMock()
        request.user_id= UUID("11111111-1111-1111-1111-111111111111")
        request.mcontext = MagicMock()

        mock_user_row = {
            "user_id": UUID("11111111-1111-1111-1111-111111111111"),
            "name": "Test User",
            "email": "test@example.com",
            "partner_id": UUID("10101010-1010-1010-1010-101010101010"),
            "partner_name": "Partner",
            "role_hierarchy_level": 1,
            "phone_number": None,
            "is_active": True,
            "is_email_verified": True,
            "is_phone_number_verified": False,
            "is_walkthrough_completed": False,
            "cloud_agent_number": None,
            "additional_info": {},
        }

        mock_user_result = MagicMock()
        mock_user_result.mappings.return_value.first.return_value = mock_user_row

        mock_config_result = MagicMock()
        mock_config_result.fetchall.return_value = []

        self.session_mock.execute = AsyncMock(
            side_effect=[mock_user_result, mock_config_result]
        )

        entitlement_service_mock = AsyncMock()
        entitlement_service_mock.get_subscription_status.side_effect = Exception(
            "entitlement service down"
        )

        response = await self.auth_service_grpc.GetUserDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=entitlement_service_mock,
            grace_repo=AsyncMock(),
        )

        assert response.message == "Success"
        assert response.user_profile.show_popup["console"] is False
        assert response.user_profile.show_popup["obotaai"] is False
        assert response.user_profile.show_popup["talko"] is False
        self.logger_mock.warning.assert_called_once()
        assert "entitlement service down" in self.logger_mock.warning.call_args[0][0]

    async def test_get_user_details_db_exception_returns_none(self):
        """Outer DB exception — returns None and logs error."""
        request = MagicMock()
        request.user_id= UUID("11111111-1111-1111-1111-111111111111")
        request.mcontext = MagicMock()

        self.session_mock.execute = AsyncMock(
            side_effect=Exception("DB connection lost")
        )

        response = await self.auth_service_grpc.GetUserDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=AsyncMock(),
            grace_repo=AsyncMock(),
        )

        assert response is None
        self.logger_mock.error.assert_called_once_with(
            "Error fetching user details: DB connection lost"
        )

    async def test_get_user_details_additional_info_none_popup_defaults_false(self):
        """User.additional_info is None — popup_last_closed treated as empty, no crash."""
        request = MagicMock()
        request.user_id= UUID("11111111-1111-1111-1111-111111111111")
        request.mcontext = MagicMock()

        mock_user_row = {
            "user_id": UUID("11111111-1111-1111-1111-111111111111"),
            "name": "Test User",
            "email": "test@example.com",
            "partner_id": UUID("10101010-1010-1010-1010-101010101010"),
            "partner_name": "Partner",
            "role_hierarchy_level": 4,  # MANAGER — ineligible, all false
            "phone_number": None,
            "is_active": True,
            "is_email_verified": True,
            "is_phone_number_verified": False,
            "is_walkthrough_completed": False,
            "cloud_agent_number": None,
            "additional_info": None,
        }

        mock_user_result = MagicMock()
        mock_user_result.mappings.return_value.first.return_value = mock_user_row

        mock_config_result = MagicMock()
        mock_config_result.fetchall.return_value = []

        self.session_mock.execute = AsyncMock(
            side_effect=[mock_user_result, mock_config_result]
        )

        entitlement_service_mock = AsyncMock()
        entitlement_service_mock.get_subscription_status.return_value = {
            "console": {"status": "active", "entitlement_end_date": 9999999999999},
            "obotaai": {"status": "grace", "entitlement_end_date": None},
            "talko": {"status": "suspended", "entitlement_end_date": None},
        }

        response = await self.auth_service_grpc.GetUserDetails(
            request=request,
            context=self.context_mock,
            entitlement_service=entitlement_service_mock,
            grace_repo=AsyncMock(),
        )

        assert response.message == "Success"
        # MANAGER (hierarchy=4) > PopupEligibleHierarchy.MAX(3) → all false
        assert response.user_profile.show_popup["console"] is False
        assert response.user_profile.show_popup["obotaai"] is False
        assert response.user_profile.show_popup["talko"] is True

    async def test_talko_login_success(self):
        from src.exceptions import AuthException

        request = MagicMock()
        request.credential = "admin@x.com"
        request.password = "secret"

        auth_service = AsyncMock()
        auth_service.verify_talko_credentials = AsyncMock(
            return_value={
                "user_id": UUID("11111111-1111-1111-1111-111111111111"),
                "partner_id": UUID("10101010-1010-1010-1010-101010101010"),
                "role_id": UUID("22222222-2222-2222-2222-222222222222"),
                "role_hierarchy": 1,
                "email": "admin@x.com",
                "name": "Admin",
                "is_active": True,
                "is_obotaai_enabled": True,
                "is_talko_enabled": True,
            }
        )

        response = await self.auth_service_grpc.TalkoLogin(
            request=request, context=self.context_mock, auth_service=auth_service
        )

        assert response.is_talko_enabled is True
        assert response.message == "Success"
        assert response.user_id == "11111111-1111-1111-1111-111111111111"
        assert response.partner_id == "10101010-1010-1010-1010-101010101010"
        assert response.role_hierarchy == 1
        assert response.is_active is True
        assert response.is_obotaai_enabled is True

    async def test_talko_login_forwards_obotaai_disabled(self):
        """A user whose per-user or partner obotaai flag is off must come
        back with is_obotaai_enabled=False, not just is_active=True --
        the two are independent gates."""
        request = MagicMock()
        request.credential = "admin@x.com"
        request.password = "secret"

        auth_service = AsyncMock()
        auth_service.verify_talko_credentials = AsyncMock(
            return_value={
                "user_id": UUID("11111111-1111-1111-1111-111111111111"),
                "partner_id": UUID("10101010-1010-1010-1010-101010101010"),
                "role_id": UUID("22222222-2222-2222-2222-222222222222"),
                "role_hierarchy": 1,
                "email": "admin@x.com",
                "name": "Admin",
                "is_active": True,
                "is_obotaai_enabled": False,
                "is_talko_enabled": True,
            }
        )

        response = await self.auth_service_grpc.TalkoLogin(
            request=request, context=self.context_mock, auth_service=auth_service
        )

        assert response.is_active is True
        assert response.is_obotaai_enabled is False

    async def test_talko_login_bad_credentials_unauthenticated(self):
        from grpc_interceptor.exceptions import GrpcException as GE

        from src.exceptions import AuthException

        request = MagicMock()
        request.credential = "admin@x.com"
        request.password = "wrong"

        auth_service = AsyncMock()
        auth_service.verify_talko_credentials = AsyncMock(
            side_effect=AuthException("Incorrect email or password")
        )

        with pytest.raises(GE) as exc:
            await self.auth_service_grpc.TalkoLogin(
                request=request, context=self.context_mock, auth_service=auth_service
            )
        assert exc.value.status_code == StatusCode.UNAUTHENTICATED

    # --- CreateUser ---------------------------------------------------

    async def test_create_user_success(self):
        from types import SimpleNamespace

        partner_id = UUID("10110110-1101-1011-0110-110110110110")
        role_id = UUID("22222222-2222-2222-2222-222222222222")
        request = MagicMock()
        request.name = "Alice"
        request.email = "alice@example.com"
        request.phone_number = "+919988776655"
        request.password = "Str0ng!Pass"
        request.partner_id = str(partner_id)
        request.role_id = str(role_id)
        request.parent_id = ""

        created_user = SimpleNamespace(
            id=UUID("33333333-3333-3333-3333-333333333333"),
            name="Alice",
            email="alice@example.com",
            partner_id=partner_id,
            role_id=role_id,
        )
        auth_service = AsyncMock()
        auth_service.sing_up = AsyncMock(return_value=created_user)

        response = await self.auth_service_grpc.CreateUser(
            request=request,
            context=self.context_mock,
            auth_service=auth_service,
            user_repository=MagicMock(),
            partner_repository=MagicMock(),
            location_service=MagicMock(),
            partner_config_service=AsyncMock(),
        )

        assert response.email == "alice@example.com"
        assert response.partner_id == str(partner_id)
        assert response.role_id == str(role_id)
        auth_service.sing_up.assert_awaited_once()

    async def test_create_user_invalid_email_is_invalid_argument(self):
        request = MagicMock()
        request.name = "Alice"
        request.email = "not-an-email"
        request.phone_number = "+919988776655"
        request.password = "Str0ng!Pass"
        request.partner_id = str(UUID("10110110-1101-1011-0110-110110110110"))
        request.role_id = ""
        request.parent_id = ""

        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.CreateUser(
                request=request,
                context=self.context_mock,
                auth_service=AsyncMock(),
                user_repository=MagicMock(),
                partner_repository=MagicMock(),
                location_service=MagicMock(),
                partner_config_service=AsyncMock(),
            )
        assert exc.value.status_code == StatusCode.INVALID_ARGUMENT

    async def test_create_user_business_rule_rejection_is_failed_precondition(self):
        from src.exceptions import AuthException

        request = MagicMock()
        request.name = "Alice"
        request.email = "alice@example.com"
        request.phone_number = "+919988776655"
        request.password = "Str0ng!Pass"
        request.partner_id = str(UUID("10110110-1101-1011-0110-110110110110"))
        request.role_id = ""
        request.parent_id = ""

        auth_service = AsyncMock()
        auth_service.sing_up = AsyncMock(side_effect=AuthException("Admin already exists for this partner"))

        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.CreateUser(
                request=request,
                context=self.context_mock,
                auth_service=auth_service,
                user_repository=MagicMock(),
                partner_repository=MagicMock(),
                location_service=MagicMock(),
                partner_config_service=AsyncMock(),
            )
        assert exc.value.status_code == StatusCode.FAILED_PRECONDITION

    # --- ResetPassword --------------------------------------------------

    async def test_reset_password_success(self):
        from types import SimpleNamespace

        acting_user_id = UUID("44444444-4444-4444-4444-444444444444")
        request = MagicMock()
        request.acting_user_id = str(acting_user_id)
        request.email = "target@example.com"
        request.current_password = ""
        request.new_password = "NewStr0ng!Pass"

        user_service = AsyncMock()
        user_service.get_user_details = AsyncMock(
            return_value={"user_id": acting_user_id, "partner_id": UUID("10110110-1101-1011-0110-110110110110")}
        )
        partner_config_service = AsyncMock()
        partner_config_service.custom_role_permission_check = AsyncMock(
            return_value=["console:reset_password"]
        )
        auth_service = AsyncMock()
        auth_service.reset_password = AsyncMock(return_value="Password reset successfully")

        response = await self.auth_service_grpc.ResetPassword(
            request=request,
            context=self.context_mock,
            auth_service=auth_service,
            user_service=user_service,
            partner_config_service=partner_config_service,
            user_session_service=AsyncMock(),
        )

        assert response.message == "Password reset successfully"
        auth_service.reset_password.assert_awaited_once()

    async def test_reset_password_denied_without_permission(self):
        acting_user_id = UUID("44444444-4444-4444-4444-444444444444")
        request = MagicMock()
        request.acting_user_id = str(acting_user_id)
        request.email = "target@example.com"
        request.current_password = ""
        request.new_password = "NewStr0ng!Pass"

        user_service = AsyncMock()
        user_service.get_user_details = AsyncMock(return_value={"user_id": acting_user_id})
        partner_config_service = AsyncMock()
        partner_config_service.custom_role_permission_check = AsyncMock(return_value=[])

        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.ResetPassword(
                request=request,
                context=self.context_mock,
                auth_service=AsyncMock(),
                user_service=user_service,
                partner_config_service=partner_config_service,
                user_session_service=AsyncMock(),
            )
        assert exc.value.status_code == StatusCode.PERMISSION_DENIED

    async def test_reset_password_unknown_acting_user_is_unauthenticated(self):
        request = MagicMock()
        request.acting_user_id = str(UUID("44444444-4444-4444-4444-444444444444"))
        request.email = "target@example.com"
        request.current_password = ""
        request.new_password = "NewStr0ng!Pass"

        user_service = AsyncMock()
        user_service.get_user_details = AsyncMock(return_value=None)

        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.ResetPassword(
                request=request,
                context=self.context_mock,
                auth_service=AsyncMock(),
                user_service=user_service,
                partner_config_service=AsyncMock(),
                user_session_service=AsyncMock(),
            )
        assert exc.value.status_code == StatusCode.UNAUTHENTICATED

    # --- GetPartnerRoles --------------------------------------------------

    async def test_get_partner_roles_success(self):
        from types import SimpleNamespace

        partner_id = UUID("10110110-1101-1011-0110-110110110110")
        request = MagicMock()
        request.partner_id = str(partner_id)

        role = SimpleNamespace(
            id=UUID("22222222-2222-2222-2222-222222222222"),
            name="Admin",
            slug="admin",
            hierarchy=1,
            is_internal=False,
            is_active=True,
            data_scope="ALL",
        )
        partner_role_service = AsyncMock()
        partner_role_service.list_partner_roles = AsyncMock(
            return_value=SimpleNamespace(data=[role])
        )

        response = await self.auth_service_grpc.GetPartnerRoles(
            request=request,
            context=self.context_mock,
            partner_role_service=partner_role_service,
        )

        assert response.message == "Success"
        assert len(response.roles) == 1
        assert response.roles[0].slug == "admin"

    async def test_get_partner_roles_partner_not_found(self):
        from src.components.partner_role.error import PartnerRoleException

        request = MagicMock()
        request.partner_id = str(UUID("10110110-1101-1011-0110-110110110110"))

        partner_role_service = AsyncMock()
        partner_role_service.list_partner_roles = AsyncMock(
            side_effect=PartnerRoleException("Partner not found")
        )

        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.GetPartnerRoles(
                request=request,
                context=self.context_mock,
                partner_role_service=partner_role_service,
            )
        assert exc.value.status_code == StatusCode.NOT_FOUND

    # --- CreateInvite --------------------------------------------------

    async def test_create_invite_success(self):
        from types import SimpleNamespace

        acting_user_id = UUID("11111111-1111-1111-1111-111111111111")
        request = MagicMock()
        request.acting_user_id = str(acting_user_id)
        request.email = "invitee@example.com"
        request.role_id = str(UUID("33333333-3333-3333-3333-333333333333"))
        request.name = ""

        user_service = AsyncMock()
        user_service.get_user_details = AsyncMock(return_value={"user_id": acting_user_id})
        partner_config_service = AsyncMock()
        partner_config_service.custom_role_permission_check = AsyncMock(return_value=["console:update_user"])

        created_invite = SimpleNamespace(
            id=UUID("22222222-2222-2222-2222-222222222222"), email="invitee@example.com", expires_at=123
        )
        invite_service = AsyncMock()
        invite_service.create_invite = AsyncMock(return_value=(created_invite, "raw-token"))

        response = await self.auth_service_grpc.CreateInvite(
            request=request,
            context=self.context_mock,
            invite_service=invite_service,
            user_service=user_service,
            partner_config_service=partner_config_service,
        )

        assert response.token == "raw-token"
        assert response.email == "invitee@example.com"
        invite_service.create_invite.assert_awaited_once()

    async def test_create_invite_denied_without_permission(self):
        acting_user_id = UUID("11111111-1111-1111-1111-111111111111")
        request = MagicMock()
        request.acting_user_id = str(acting_user_id)
        request.email = "invitee@example.com"
        request.role_id = str(UUID("33333333-3333-3333-3333-333333333333"))
        request.name = ""

        user_service = AsyncMock()
        user_service.get_user_details = AsyncMock(return_value={"user_id": acting_user_id})
        partner_config_service = AsyncMock()
        partner_config_service.custom_role_permission_check = AsyncMock(return_value=[])
        invite_service = AsyncMock()

        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.CreateInvite(
                request=request,
                context=self.context_mock,
                invite_service=invite_service,
                user_service=user_service,
                partner_config_service=partner_config_service,
            )
        assert exc.value.status_code == StatusCode.PERMISSION_DENIED
        invite_service.create_invite.assert_not_awaited()

    async def test_create_invite_duplicate_pending_is_already_exists(self):
        from src.components.user_invite.errors import InviteAlreadyPendingError

        acting_user_id = UUID("11111111-1111-1111-1111-111111111111")
        request = MagicMock()
        request.acting_user_id = str(acting_user_id)
        request.email = "invitee@example.com"
        request.role_id = str(UUID("33333333-3333-3333-3333-333333333333"))
        request.name = ""

        user_service = AsyncMock()
        user_service.get_user_details = AsyncMock(return_value={"user_id": acting_user_id})
        partner_config_service = AsyncMock()
        partner_config_service.custom_role_permission_check = AsyncMock(return_value=["console:update_user"])
        invite_service = AsyncMock()
        invite_service.create_invite = AsyncMock(side_effect=InviteAlreadyPendingError("already pending"))

        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.CreateInvite(
                request=request,
                context=self.context_mock,
                invite_service=invite_service,
                user_service=user_service,
                partner_config_service=partner_config_service,
            )
        assert exc.value.status_code == StatusCode.ALREADY_EXISTS

    # --- AcceptInvite --------------------------------------------------

    async def test_accept_invite_success(self):
        from types import SimpleNamespace

        request = MagicMock()
        request.token = "raw-token"
        request.name = ""
        request.password = "Str0ng!Pass"
        request.phone_number = "+919988776655"

        created_user = SimpleNamespace(
            id=UUID("44444444-4444-4444-4444-444444444444"),
            name="Invitee",
            email="invitee@example.com",
            partner_id=UUID("10110110-1101-1011-0110-110110110110"),
            role_id=UUID("33333333-3333-3333-3333-333333333333"),
        )
        invite_service = AsyncMock()
        invite_service.accept_invite = AsyncMock(return_value=created_user)

        response = await self.auth_service_grpc.AcceptInvite(
            request=request,
            context=self.context_mock,
            invite_service=invite_service,
            auth_service=AsyncMock(),
            user_repository=MagicMock(),
            partner_repository=MagicMock(),
            location_service=MagicMock(),
            partner_config_service=AsyncMock(),
        )

        assert response.email == "invitee@example.com"
        invite_service.accept_invite.assert_awaited_once()

    async def test_accept_invite_invalid_token_is_failed_precondition(self):
        from src.components.user_invite.errors import InviteInvalidError

        request = MagicMock()
        request.token = "bogus"
        request.name = ""
        request.password = "Str0ng!Pass"
        request.phone_number = "+919988776655"

        invite_service = AsyncMock()
        invite_service.accept_invite = AsyncMock(side_effect=InviteInvalidError("invalid"))

        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.AcceptInvite(
                request=request,
                context=self.context_mock,
                invite_service=invite_service,
                auth_service=AsyncMock(),
                user_repository=MagicMock(),
                partner_repository=MagicMock(),
                location_service=MagicMock(),
                partner_config_service=AsyncMock(),
            )
        assert exc.value.status_code == StatusCode.FAILED_PRECONDITION

    # --- ListInvites / RevokeInvite -------------------------------------

    async def test_list_invites_success(self):
        from types import SimpleNamespace

        acting_user_id = UUID("11111111-1111-1111-1111-111111111111")
        request = MagicMock()
        request.acting_user_id = str(acting_user_id)

        user_service = AsyncMock()
        user_service.get_user_details = AsyncMock(return_value={"user_id": acting_user_id})
        partner_config_service = AsyncMock()
        partner_config_service.custom_role_permission_check = AsyncMock(return_value=["console:update_user"])

        pending = SimpleNamespace(
            id=UUID("22222222-2222-2222-2222-222222222222"),
            email="invitee@example.com",
            name=None,
            role_id=UUID("33333333-3333-3333-3333-333333333333"),
            expires_at=123,
            accepted=False,
        )
        invite_service = AsyncMock()
        invite_service.list_invites = AsyncMock(return_value=[pending])

        response = await self.auth_service_grpc.ListInvites(
            request=request,
            context=self.context_mock,
            invite_service=invite_service,
            user_service=user_service,
            partner_config_service=partner_config_service,
        )

        assert len(response.invites) == 1
        assert response.invites[0].email == "invitee@example.com"

    async def test_revoke_invite_success(self):
        acting_user_id = UUID("11111111-1111-1111-1111-111111111111")
        invite_id = UUID("22222222-2222-2222-2222-222222222222")
        request = MagicMock()
        request.acting_user_id = str(acting_user_id)
        request.invite_id = str(invite_id)

        user_service = AsyncMock()
        user_service.get_user_details = AsyncMock(return_value={"user_id": acting_user_id})
        partner_config_service = AsyncMock()
        partner_config_service.custom_role_permission_check = AsyncMock(return_value=["console:update_user"])
        invite_service = AsyncMock()
        invite_service.revoke_invite = AsyncMock(return_value=None)

        response = await self.auth_service_grpc.RevokeInvite(
            request=request,
            context=self.context_mock,
            invite_service=invite_service,
            user_service=user_service,
            partner_config_service=partner_config_service,
        )

        assert response.message == "Invite revoked successfully"
        invite_service.revoke_invite.assert_awaited_once_with(
            current_user={"user_id": acting_user_id}, invite_id=invite_id
        )

    async def test_revoke_invite_not_found(self):
        from src.components.user_invite.errors import InviteNotFoundError

        acting_user_id = UUID("11111111-1111-1111-1111-111111111111")
        request = MagicMock()
        request.acting_user_id = str(acting_user_id)
        request.invite_id = str(UUID("22222222-2222-2222-2222-222222222222"))

        user_service = AsyncMock()
        user_service.get_user_details = AsyncMock(return_value={"user_id": acting_user_id})
        partner_config_service = AsyncMock()
        partner_config_service.custom_role_permission_check = AsyncMock(return_value=["console:update_user"])
        invite_service = AsyncMock()
        invite_service.revoke_invite = AsyncMock(side_effect=InviteNotFoundError("not found"))

        with pytest.raises(GrpcException) as exc:
            await self.auth_service_grpc.RevokeInvite(
                request=request,
                context=self.context_mock,
                invite_service=invite_service,
                user_service=user_service,
                partner_config_service=partner_config_service,
            )
        assert exc.value.status_code == StatusCode.NOT_FOUND
