"""The public developer sandbox (ENV=sandbox).

Separate deployment and database; test money only. To make it usable without real email, SMS or document checks:

* Email and SMS one-time codes are not sent; the code is always ``CODE``.
* A business owner can mark their own business verified (``POST /api/sandbox/merchants/{id}/verify``), and a POS
  Connect application is approved at once.
* Top-ups go through the mock Yellow Card rail and ``POST /api/dev/yellowcard/simulate``.

None of this is reachable in production (``enabled()`` is False there) and the sandbox refuses to start with live
provider settings (``Settings.sandbox_never_live``).
"""
from app.core.config import get_settings

CODE = "000000"


def enabled() -> bool:
    return get_settings().is_sandbox
