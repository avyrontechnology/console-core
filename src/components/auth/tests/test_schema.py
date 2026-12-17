from uuid import uuid4

from src.components.auth.schema import UserNewResponse


class TestUserNewResponse:
    def test_accepts_missing_phone_number(self):
        """GET /get_users_by_partner failed for any partner with a user whose
        phone_number is NULL in the DB, because this field was typed as a
        required str. Real rows can have a NULL phone_number."""
        response = UserNewResponse(
            id=uuid4(),
            name="V User",
            email="v@example.com",
            phone_number=None,
            role="superadmin",
            role_hierarchy=0,
        )
        assert response.phone_number is None

    def test_accepts_present_phone_number(self):
        response = UserNewResponse(
            id=uuid4(),
            name="V User",
            email="v@example.com",
            phone_number="+911234567890",
            role="superadmin",
            role_hierarchy=0,
        )
        assert response.phone_number == "+911234567890"
