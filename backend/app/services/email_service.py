from __future__ import annotations

import secrets

from app.business.email_verification import build_password_reset_link
from app.core.config import get_settings
from app.integrations.resend_client import send_resend_email

PASSWORD_RESET_TTL_SECONDS = 3600


async def send_password_reset_email(email: str, *, token: str | None = None, name: str | None = None) -> bool:
    settings = get_settings()
    if not settings.resend_api_key:
        return False

    reset_token = token or secrets.token_urlsafe(32)
    reset_link = build_password_reset_link(reset_token)
    from app.integrations import email_brand as eb

    content = (
        eb.heading("Reset your password")
        + eb.paragraph(f"Hello {eb.esc(name or 'there')},")
        + eb.paragraph("We received a request to reset your BukkaPay password. Choose a new one here:")
        + eb.button("Reset my password", reset_link)
        + eb.note("This link expires in 1 hour. If you didn't ask for it, ignore this email &mdash; "
                  "your password won't change.")
    )
    await send_resend_email(
        to=email,
        subject="Reset your BukkaPay password",
        html=eb.layout(content, preheader="Reset your BukkaPay password"),
        text=(
            f"Hello {name or 'there'}!\n\n"
            "We received a request to reset your BukkaPay password.\n\n"
            f"{reset_link}"
        ),
    )
    return True


def _mask_email(email: str) -> str:
    local, _, domain = (email or "").partition("@")
    return f"{local[:2]}•••@{domain}" if domain else "•••"


async def send_contact_changed_email(email: str, *, name: str | None, what: str, new_value: str | None,
                                     by_admin: bool = False) -> bool:
    """Tell the address on file that the account's email or mobile number changed.
    Sent to the OLD address when the email changes, so a takeover can't go unnoticed."""
    settings = get_settings()
    if not settings.resend_api_key:
        return False
    from app.integrations import email_brand as eb

    shown = _mask_email(new_value) if what == "email address" and new_value else (new_value or "")
    who = "Our support team changed" if by_admin else "You changed"
    content = (
        eb.heading(f"Your {what} was changed")
        + eb.paragraph(f"Hello {eb.esc(name or 'there')},")
        + eb.paragraph(f"{who} the {eb.esc(what)} on your BukkaPay account"
                       + (f" to <b>{eb.esc(shown)}</b>." if shown else "."))
        + eb.note(f"If this wasn't you, contact {eb.esc(settings.support_email)} right away so we can secure "
                  "your account.")
    )
    await send_resend_email(
        to=email, subject=f"Your BukkaPay {what} was changed",
        html=eb.layout(content, preheader=f"Your BukkaPay {what} was changed"),
        text=(f"Hello {name or 'there'},\n\n{who} the {what} on your BukkaPay account"
              + (f" to {shown}." if shown else ".")
              + f"\n\nIf this wasn't you, contact {settings.support_email} right away."),
    )
    return True
