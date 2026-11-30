from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.enums import KycDocumentType, KycStatus
from app.models.user import User


async def submit_kyc(
    db: AsyncSession, user: User, *, full_name: str, document_type: str, document_number: str,
    photo_url: str | None = None,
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

    user.kyc_full_name = full_name.strip()
    user.kyc_document_type = document_type
    user.kyc_document_number = document_number.strip()
    user.kyc_status = KycStatus.PENDING
    user.kyc_submitted_at = datetime.now(UTC)
    user.kyc_reviewed_at = None
    user.kyc_rejection_reason = None
    # The KYC selfie becomes the profile avatar right away rather than
    # waiting on approval — it's the one real photo of the user BukkaPay
    # ever has, versus whatever generic placeholder was there before.
    if photo_url:
        user.avatar = photo_url
    await db.flush()
    return user
