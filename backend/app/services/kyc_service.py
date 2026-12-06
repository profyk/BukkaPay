from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.enums import KycDocumentType, KycStatus
from app.models.user import User

# Passports have one page to photograph (the photo page); ID cards and driver's licences have two sides.
TWO_SIDED = {KycDocumentType.NATIONAL_ID.value, KycDocumentType.DRIVER_LICENSE.value}


def _evidence(user: User, ref: str | None, what: str) -> str:
    """A photo the customer uploaded to their own private KYC folder (app.api.upload, purpose "kyc").
    Development without storage also accepts the inline image the upload endpoint returns there."""
    ref = (ref or "").strip()
    if not ref:
        raise ApiError(f"Add a photo of {what}. If you don't see this step, please update the app.")
    if ref.startswith(f"storage://documents/kyc/{user.id}/"):
        return ref
    if ref.startswith("data:image/") and not get_settings().is_production:
        return ref
    raise ApiError(f"The photo of {what} couldn't be used. Please take it again.")


async def submit_kyc(
    db: AsyncSession, user: User, *, full_name: str, document_type: str, document_number: str,
    photo_url: str | None = None, document_front_url: str | None = None, document_back_url: str | None = None,
) -> User:
    if not full_name.strip():
        raise ApiError("Full legal name is required")
    if document_type not in KycDocumentType.__members__.values():
        raise ApiError(f"Unsupported document type: {document_type}")
    if not document_number.strip():
        raise ApiError("Document number is required")
    from app.governance import onboarding

    # South African residents: a real SA ID (13 digits, date of birth, check digit, 18+) or a passport.
    document_number, _manual = onboarding.check_kyc_document(user.residence_country, document_type, document_number)
    if user.kyc_status == KycStatus.APPROVED:
        raise ApiError("Your identity is already verified")
    passport = document_type == KycDocumentType.PASSPORT.value
    front = _evidence(user, document_front_url, "your passport's photo page" if passport else "the front of your document")
    back = _evidence(user, document_back_url, "the back of your document") if document_type in TWO_SIDED else None
    selfie = _evidence(user, photo_url, "your face (selfie)")

    user.kyc_full_name = full_name.strip()
    user.kyc_document_type = document_type
    user.kyc_document_number = document_number.strip()
    user.kyc_status = KycStatus.PENDING
    user.kyc_submitted_at = datetime.now(UTC)
    user.kyc_reviewed_at = None
    user.kyc_rejection_reason = None
    user.kyc_document_front_url, user.kyc_document_back_url, user.kyc_selfie_url = front, back, selfie
    # The KYC selfie becomes the profile avatar right away rather than
    # waiting on approval — it's the one real photo of the user BukkaPay
    # ever has, versus whatever generic placeholder was there before.
    user.avatar = selfie
    await db.flush()
    return user
