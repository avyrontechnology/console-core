class InviteException(Exception):
    pass


class InviteNotFoundError(InviteException):
    pass


class InviteInvalidError(InviteException):
    """Raised when a token is unknown, expired, or already accepted."""


class InviteAlreadyPendingError(InviteException):
    """Raised when an unexpired, unaccepted invite already exists for the email+partner."""
