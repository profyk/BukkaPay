
from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.core.client_ip import client_ip as _client_ip
from app.core.errors import ApiError
from app.core.logging import log
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.integrations import supabase_auth
from app.models.user import User
from app.schemas.base import CamelModel
from app.schemas.user import (
    AppleSignInRequest,
    AuthTokenResponse,
    ContactChangeCompleteRequest,
    ContactChangeResendRequest,
    ContactChangeStartRequest,
    ForgotPasswordRequest,
    GoogleSignInRequest,
    LoginRequest,
    OtpRequestRequest,
    OtpVerifyRequest,
    PhoneVerifyRequest,
    PinStatusResponse,
    ResetPasswordRequest,
    SetPinRequest,
    SignupRequest,
    UpdateProfileRequest,
    UserLoginPayload,
    UserMePayload,
    UserProfilePayload,
    VerifyEmailRequest,
)
from app.security.turnstile import human_check
from app.services import (
    auth_service,
    contact_change,
    phone_verification,
    pin_service,
    social_auth_service,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/signup", status_code=201, dependencies=[Depends(rate_limit("auth-signup", 10, 3600)), Depends(human_check)])
async def signup(body: SignupRequest, db: AsyncSession = Depends(get_db)) -> AuthTokenResponse:
    user = await auth_service.signup(
        db,
        name=body.name,
        email=body.email,
        username=body.username,
        password=body.password,
        phone=body.phone,
        country_code=body.country_code,
        residence_country=body.residence_country,
        accept_terms=body.accept_terms,
        preferred_language=body.preferred_language,
        app=body.app,
    )
    token, _ = await auth_service.create_session_for_user(db, user.id)
    return AuthTokenResponse.model_validate({"token": token, "user": user})


@router.post("/login", dependencies=[Depends(rate_limit("auth-login", 20, 900)), Depends(human_check)])
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)) -> AuthTokenResponse:
    user, _ = await auth_service.login(db, email=body.email, password=body.password)
    await auth_service.ensure_account_allowed(db, user, app=body.app)
    token, _ = await auth_service.create_session_for_user(db, user.id)
    return AuthTokenResponse.model_validate(
        {"token": token, "user": UserLoginPayload.model_validate(user)}
    )


@router.post("/google", dependencies=[Depends(rate_limit("auth-social", 30, 900))])
async def google_login(body: GoogleSignInRequest, db: AsyncSession = Depends(get_db)) -> AuthTokenResponse:
    if body.id_token:
        identity = social_auth_service.verify_google(body.id_token)
    elif body.access_token:  # BukkaPay's own Google button on the web dashboards
        identity = await social_auth_service.verify_google_access_token(body.access_token)
    else:
        raise ApiError("Google didn't return a sign-in token. Please try again.", status_code=400)
    user = await social_auth_service.sign_in(
        db, identity, name=body.name, residence_country=body.residence_country, accept_terms=body.accept_terms,
        username=body.username, phone=body.phone, app=body.app,
    )
    token, _ = await auth_service.create_session_for_user(db, user.id)
    return AuthTokenResponse.model_validate({"token": token, "user": UserLoginPayload.model_validate(user)})


@router.post("/apple", dependencies=[Depends(rate_limit("auth-social", 30, 900))])
async def apple_login(body: AppleSignInRequest, db: AsyncSession = Depends(get_db)) -> AuthTokenResponse:
    identity = social_auth_service.verify_apple(body.identity_token, body.nonce)
    user = await social_auth_service.sign_in(
        db, identity, name=body.name, residence_country=body.residence_country, accept_terms=body.accept_terms,
        username=body.username, phone=body.phone, app=body.app,
    )
    token, _ = await auth_service.create_session_for_user(db, user.id)
    return AuthTokenResponse.model_validate({"token": token, "user": UserLoginPayload.model_validate(user)})


@router.post("/otp/request", dependencies=[Depends(rate_limit("auth-otp-request", 5, 600))])
async def request_otp(body: OtpRequestRequest, db: AsyncSession = Depends(get_db)) -> dict:
    """Email a one-time code (Supabase Auth, delivered by Resend)."""
    if not supabase_auth.is_configured():
        raise ApiError("Email codes are not configured on this environment", status_code=503)
    email = body.email.strip().lower()
    result = await db.execute(select(User).where(User.email == email, User.deleted_at.is_(None)))
    user = result.scalar_one_or_none()
    # Codes only confirm an email (a new sign-up); they are not a way to sign
    # in. Same answer either way, so this can't be used to find accounts.
    if user is not None and not user.verified:
        try:
            await auth_service.send_email_code(email)
        except ApiError:
            raise
        except Exception as e:
            log.error("email_code_send_failed", error=type(e).__name__)
            raise ApiError("We couldn't send the code just now. Please try again in a minute.", status_code=503) from e
    return {"success": True, "message": "If this email is waiting for confirmation, a code has been sent."}


@router.post("/otp/verify", dependencies=[Depends(rate_limit("auth-otp-verify", 10, 600))])
async def verify_otp(body: OtpVerifyRequest, db: AsyncSession = Depends(get_db)) -> AuthTokenResponse:
    """Confirm a new sign-up's email with the emailed code, then sign in.
    Only for accounts that are not verified yet: a verified account signs in
    with its password, Google or Apple, never with an emailed code."""
    existing = (await db.execute(select(User).where(
        User.email == body.email.strip().lower(), User.deleted_at.is_(None),
    ))).scalar_one_or_none()
    if existing is not None and existing.verified:
        raise ApiError("This email is already confirmed. Sign in with your password.", status_code=400)
    user = await auth_service.verify_email(db, email=body.email, token=body.code)
    if body.app is not None:
        await auth_service.ensure_account_allowed(db, user, app=body.app)
    if user.frozen:
        raise ApiError("Your account is restricted", status_code=403)
    token, _ = await auth_service.create_session_for_user(db, user.id)
    return AuthTokenResponse.model_validate({"token": token, "user": UserLoginPayload.model_validate(user)})


@router.post("/logout")
async def logout(
    authorization: str | None = Header(default=None), db: AsyncSession = Depends(get_db)
) -> dict:
    token = (authorization or "").removeprefix("Bearer ").strip()
    if token:
        await auth_service.logout(db, token)
    return {"success": True}


@router.post(
    "/forgot-password", dependencies=[Depends(rate_limit("auth-forgot-password", 5, 3600)), Depends(human_check)]
)
async def forgot_password(body: ForgotPasswordRequest, db: AsyncSession = Depends(get_db)) -> dict:
    await auth_service.request_password_reset(db, body.email)
    return {
        "success": True,
        "message": "If an account with that email exists, you will receive reset instructions shortly.",
    }


@router.post("/reset-password", dependencies=[Depends(rate_limit("auth-reset", 10, 900))])
async def reset_password(body: ResetPasswordRequest, db: AsyncSession = Depends(get_db)) -> dict:
    await auth_service.reset_password(db, token=body.token, password=body.password)
    return {"success": True, "message": "Password reset successful. Please log in again."}


@router.post("/email/verify", dependencies=[Depends(rate_limit("auth-otp-verify", 10, 600))])
async def verify_email(body: VerifyEmailRequest, db: AsyncSession = Depends(get_db)) -> dict:
    user = await auth_service.verify_email(db, email=body.email, token=body.token)
    return {"success": True, "message": "Email verified successfully.", "user": UserMePayload.model_validate(user)}


@router.get("/me")
async def me(
    user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> UserMePayload:
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None:
        raise ApiError("User not found", status_code=404)
    return UserMePayload.model_validate(user)


@router.patch("/profile")
async def update_profile(
    body: UpdateProfileRequest,
    user_id=Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> UserProfilePayload:
    user = await auth_service.update_profile(
        db, user_id, name=body.name, phone=body.phone, avatar=body.avatar
    )
    return UserProfilePayload.model_validate(user)


@router.post("/phone/send-code", dependencies=[Depends(rate_limit("phone-code-send", 8, 3600))])
async def send_phone_code(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    """Text a 6-digit code (BulkSMS) to the number on the account, to confirm it.
    To use a different number, open a contact change request (/contact-change)."""
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    return await phone_verification.send_code(db, user)


@router.post("/phone/verify", dependencies=[Depends(rate_limit("phone-code-verify", 20, 600))])
async def verify_phone_code(
    body: PhoneVerifyRequest, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> UserMePayload:
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    user = await phone_verification.verify_code(db, user, body.code)
    return UserMePayload.model_validate(user)


# ─── Changing the email or mobile number: codes to the current AND the new contact ───


@router.post("/contact-change", status_code=201, dependencies=[Depends(rate_limit("contact-change", 10, 3600))])
async def start_contact_change(
    body: ContactChangeStartRequest, request: Request, user_id=Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The customer types the current value and the new one; a code goes to each
    (app.services.contact_change). Nothing changes yet."""
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    req = await contact_change.start(db, user, kind=body.kind, old_value=body.old_value, new_value=body.new_value,
                                     ip=_client_ip(request),
                                     user_agent=request.headers.get("user-agent"))
    return contact_change.present(req)


@router.get("/contact-change/pending")
async def pending_contact_change(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    """An open request (e.g. one support opened for the customer) to finish in the app."""
    req = await contact_change.pending_for(db, user_id)
    return {"request": contact_change.present(req) if req else None}


@router.post("/contact-change/{request_id}/complete",
             dependencies=[Depends(rate_limit("contact-change-complete", 20, 600))])
async def complete_contact_change(
    request_id: str, body: ContactChangeCompleteRequest, user_id=Depends(get_current_user_id),
    authorization: str | None = Header(default=None), db: AsyncSession = Depends(get_db),
) -> UserMePayload:
    """Both codes + password (or PIN). Only then does the email / number change;
    every other session is signed out and the old contact is told."""
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    req = await contact_change.get_own(db, user_id, request_id)
    token = (authorization or "").removeprefix("Bearer ").strip() or None
    user = await contact_change.complete(db, user, req, old_code=body.old_code, new_code=body.new_code,
                                         password=body.password, pin=body.pin, keep_session=token)
    return UserMePayload.model_validate(user)


@router.post("/contact-change/{request_id}/resend",
             dependencies=[Depends(rate_limit("contact-change-resend", 20, 3600))])
async def resend_contact_change(
    request_id: str, body: ContactChangeResendRequest, user_id=Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    req = await contact_change.get_own(db, user_id, request_id)
    return await contact_change.resend(db, req, body.side)


@router.post("/contact-change/{request_id}/cancel")
async def cancel_contact_change(
    request_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db),
) -> dict:
    req = await contact_change.get_own(db, user_id, request_id)
    await contact_change.cancel(db, req, by="customer")
    return {"success": True}


# ─── Biometric sign-in (device credential; app.services.biometric_service) ───


class BiometricEnrollIn(CamelModel):
    name: str | None = None
    platform: str
    password: str | None = None
    pin: str | None = None


@router.post("/biometric/enroll", status_code=201, dependencies=[Depends(rate_limit("biometric-enroll", 10, 3600))])
async def biometric_enroll(body: BiometricEnrollIn, user_id=Depends(get_current_user_id),
                           db: AsyncSession = Depends(get_db)) -> dict:
    from app.services import biometric_service

    user = await db.get(User, user_id)
    device, secret = await biometric_service.enroll(db, user, name=body.name or "Phone", platform=body.platform,
                                                    password=body.password, pin=body.pin)
    return {"deviceId": str(device.id), "secret": secret}


class BiometricLoginIn(CamelModel):
    device_id: str
    secret: str


@router.post("/biometric/login", dependencies=[Depends(rate_limit("auth-login", 20, 900))])
async def biometric_login(body: BiometricLoginIn, db: AsyncSession = Depends(get_db)) -> dict:
    """The phone's Face ID / fingerprint released this device's secret. Answers with a session and the
    rotated secret the phone must store for next time."""
    from app.services import biometric_service

    user, token, fresh = await biometric_service.login(db, device_id=body.device_id, secret=body.secret)
    payload = AuthTokenResponse.model_validate({"token": token, "user": UserLoginPayload.model_validate(user)})
    return {**payload.model_dump(by_alias=True, mode="json"), "deviceSecret": fresh}


@router.get("/biometric/devices")
async def biometric_devices(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.services import biometric_service

    return await biometric_service.devices(db, user_id)


@router.delete("/biometric/devices/{device_id}")
async def biometric_revoke(device_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    from app.services import biometric_service

    await biometric_service.revoke(db, await db.get(User, user_id), device_id)
    return {"success": True}


# ─── Biometric payments: confirm with Face ID / fingerprint (app.services.biometric_pay) ───


class BiometricPayEnrollIn(CamelModel):
    pin: str
    platform: str
    name: str | None = None


class BiometricPayChallengeIn(CamelModel):
    key_id: str


@router.post("/biometric-pay/enroll", status_code=201,
             dependencies=[Depends(rate_limit("biometric-pay-enroll", 10, 3600))])
async def biometric_pay_enroll(body: BiometricPayEnrollIn, user_id=Depends(get_current_user_id),
                               db: AsyncSession = Depends(get_db)) -> dict:
    from app.services import biometric_pay

    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    key, secret = await biometric_pay.enroll(db, user, pin=body.pin, name=body.name or "Phone",
                                             platform=body.platform)
    return {"keyId": str(key.id), "secret": secret}


@router.post("/biometric-pay/challenge", dependencies=[Depends(rate_limit("biometric-pay-challenge", 60, 600))])
async def biometric_pay_challenge(body: BiometricPayChallengeIn, user_id=Depends(get_current_user_id),
                                  db: AsyncSession = Depends(get_db)) -> dict:
    from app.services import biometric_pay

    return await biometric_pay.challenge(db, user_id, body.key_id)


@router.get("/biometric-pay/keys")
async def biometric_pay_keys(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.services import biometric_pay

    return await biometric_pay.keys(db, user_id)


@router.delete("/biometric-pay/keys/{key_id}")
async def biometric_pay_revoke(key_id: str, user_id=Depends(get_current_user_id),
                               db: AsyncSession = Depends(get_db)) -> dict:
    from app.services import biometric_pay

    await biometric_pay.revoke(db, user_id, key_id)
    return {"success": True}


@router.get("/pin/status")
async def pin_status(
    user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> PinStatusResponse:
    status = await pin_service.get_status(db, user_id)
    return PinStatusResponse.model_validate(status)


@router.post("/pin", dependencies=[Depends(rate_limit("pin-set", 10, 3600))])
async def set_pin(
    body: SetPinRequest, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> dict:
    await pin_service.set_pin(db, user_id, new_pin=body.new_pin, current_pin=body.current_pin)
    return {"success": True}
