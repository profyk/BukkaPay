from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.enums import KycDocumentType, KycStatus
from app.models.user import User

# Passports have one page to photograph (the photo page); ID cards and driver's licences have two sides.
TWO_SIDED = {KycDocumentType.NATIONAL_ID.value, KycDocumentType.DRIVER_LICENSE.value}


async def submit_kyc(
    db: AsyncSession, user: User, *, full_name: str, document_type: str, document_number: str,
    photo_url: str | None = None, document_front_url: str | None = None, document_back_url: str | None = None,
    consent: bool = False,
) -> User:
    """Manual verification: photos reviewed by the compliance team. When Smile ID is the verifier, this path is
    closed (its checks include liveness, which a photo upload can't); KYC_PROVIDER=manual reopens it."""
    from app.kyc import records, smile

    if smile.mode() == "smileid":
        raise ApiError("Please update the app to verify your identity", status_code=409)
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
    photos = {"document_front": (document_front_url,
                                 "your passport's photo page" if passport else "the front of your document")}
    if document_type in TWO_SIDED:
        photos["document_back"] = (document_back_url, "the back of your document")
    photos["selfie"] = (photo_url, "your face (selfie)")
    await records.create_manual(db, user_id=user.id, country=user.residence_country, document_type=document_type,
                                document_number=document_number.strip(), full_name=full_name.strip(),
                                consent=consent, photos=photos)

    user.kyc_full_name = full_name.strip()
    user.kyc_document_type = document_type
    user.kyc_document_number = document_number.strip()
    user.kyc_status = KycStatus.PENDING
    user.kyc_submitted_at = datetime.now(UTC)
    user.kyc_reviewed_at = None
    user.kyc_rejection_reason = None
    # The verification selfie is biometric evidence kept for FICA: it is not reused as the profile picture
    # (POPIA purpose limitation, s13/s15).
    await db.flush()
    return user
