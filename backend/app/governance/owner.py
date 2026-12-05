"""The platform owner is the one and only super admin, forever.

Enforced three times: here (service checks with clear errors), in the
database (trigger + unique index from migration 0024, so no script, console
query or future bug can create a second super admin or remove the owner),
and in the admin panel (Super Admin is never offered as a role)."""

import os

# The owner's email is a secret, not code: set OWNER_EMAIL on the API and worker (production refuses to start
# without it). It must be the email the database guards were created with (migration 0024), i.e. the owner's
# existing admin login. Development and tests use a placeholder.
OWNER_EMAIL = (os.environ.get("OWNER_EMAIL") or "owner@bukkapay.example").strip().lower()


def is_owner_email(email: str | None) -> bool:
    return (email or "").strip().lower() == OWNER_EMAIL
