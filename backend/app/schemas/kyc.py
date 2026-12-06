from app.schemas.base import CamelModel, OptionalJsDateTime


class KycSubmitRequest(CamelModel):
    full_name: str
    document_type: str
    document_number: str
    photo_url: str | None = None          # the live selfie (also the profile picture)
    document_front_url: str | None = None  # ID card / licence front, or the passport photo page
    document_back_url: str | None = None   # ID card / licence back (not for passports)
    consent: bool | None = None             # the customer agreed to app.kyc.records.CONSENT_TEXT


class KycStatusResponse(CamelModel):
    kyc_status: str
    kyc_full_name: str | None = None
    kyc_document_type: str | None = None
    kyc_document_number: str | None = None
    kyc_submitted_at: OptionalJsDateTime = None
    kyc_reviewed_at: OptionalJsDateTime = None
    kyc_rejection_reason: str | None = None
    kyc_document_photos: bool = False  # the document photos and selfie are on file (never their links)
    kyc_method: str | None = None      # manual | smileid
