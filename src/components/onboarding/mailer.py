import asyncio
import smtplib
from email.message import EmailMessage

from src.components.auth.error import OtpMediumMissing
from src.core.environment import ENV
from src.loggers.console_service_logger import ConsoleServiceLogger


def _send_smtp_email(to_email: str, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = ENV.SMTP_FROM_EMAIL
    msg["To"] = to_email
    msg.set_content(body)

    with smtplib.SMTP(ENV.SMTP_HOST, ENV.SMTP_PORT, timeout=15) as server:
        if ENV.SMTP_USE_TLS:
            server.starttls()
        if ENV.SMTP_USER and ENV.SMTP_PASSWORD:
            server.login(ENV.SMTP_USER, ENV.SMTP_PASSWORD)
        server.send_message(msg)


async def send_onboarding_otp_email(
    email: str,
    otp: str,
    workspace_name: str,
    logger: ConsoleServiceLogger,
) -> None:
    """Send a 6-digit onboarding verification OTP.

    Uses SMTP when configured. In local/dev (or when OTP_LOG_FALLBACK=true),
    logs the code so end-to-end onboarding can be tested without SMTP.
    In non-local environments without SMTP, fails closed.
    """
    subject = f"Your Otoba verification code: {otp}"
    body = (
        f"Welcome to Otoba!\n\n"
        f"Use this 6-digit code to verify your email and create your "
        f"workspace '{workspace_name}':\n\n"
        f"    {otp}\n\n"
        f"This code expires in 15 minutes. If you didn't request this, you can "
        f"safely ignore this email.\n"
    )

    if ENV.SMTP_HOST and ENV.SMTP_FROM_EMAIL:
        await asyncio.to_thread(_send_smtp_email, email, subject, body)
        logger.info(f"Onboarding OTP email sent to {email}")
        return

    env_name = (ENV.ENVIRONMENT or "").strip().lower()
    is_local = env_name in ("", "local", "dev", "development")
    if ENV.OTP_LOG_FALLBACK or is_local:
        logger.warning(
            f"[DEV OTP] SMTP not configured; onboarding OTP for {email} "
            f"(workspace={workspace_name}) is {otp}"
        )
        return

    raise OtpMediumMissing(
        "Email OTP delivery is not configured on this server (missing SMTP settings)."
    )
