"""Frontend ↔ backend contract gate: every API path any BukkaPay app calls must exist on the backend.
A path that doesn't exist is a dead button / broken flow. Run from backend/:

    python scripts/check_frontend_contract.py

Paths built at runtime from a fixed set of values (e.g. /admin/cards/{id}/{freeze|unfreeze|cancel}) are listed in
DYNAMIC with the values they can take, and each expansion is checked too.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("SECRET_KEY", "contract-check")

from fastapi.routing import APIRoute  # noqa: E402

import app.main as main  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
APPS = {"customer": "apps/customer", "merchant": "apps/merchant", "admin": "apps/admin/artifacts/bukkapay-admin/src",
        "website": "apps/website", "pay": "apps/pay"}
SKIP_DIRS = {"node_modules", ".next", "dist", ".expo", "build", "android", "ios"}
CALL = re.compile(r"""["'`](/(?:api/|admin/)[^"'`\s?#]*)""")
# Apps whose API helper takes paths without the /api/v1 prefix: api("/merchants/…") → /api/merchants/…
WRAPPED = {"merchant": "apps/merchant", "pos-portal": "apps/pos-portal"}
WRAPPED_CALL = re.compile(r"""\bapi(?:<[^>]*>)?\(\s*["'`](/(?!api/)[a-z][^"'`\s?#]*)""")
# Call sites whose last segment is chosen at runtime from a known set.
DYNAMIC = {
    "/api/admin/cards/X/X": ["/api/admin/cards/X/freeze", "/api/admin/cards/X/unfreeze", "/api/admin/cards/X/cancel"],
    "/api/admin/wallets/X/X": ["/api/admin/wallets/X/block", "/api/admin/wallets/X/unblock"],
}


def walk(routes, prefix=""):
    for r in routes:
        if type(r).__name__ == "_IncludedRouter":
            yield from walk(r.original_router.routes, prefix + (getattr(r.include_context, "prefix", "") or ""))
        elif isinstance(r, APIRoute):
            yield prefix + r.path
        elif hasattr(r, "routes"):
            yield from walk(r.routes, prefix + getattr(r, "path", ""))


def norm(p: str) -> str:
    return (re.sub(r"^/api/v1/", "/api/", p).rstrip("/")) or "/"


def main_() -> int:
    paths = {norm(p) for p in walk(main.create_app().routes)}
    patterns = [re.compile("^" + re.sub(r"\\{[^}]+\\}", "[^/]+", re.escape(p)) + "$") for p in paths]
    prefixes = [re.escape(p) for p in paths]

    def exists(p: str) -> bool:
        if p in DYNAMIC:
            return all(any(rx.match(x) for rx in patterns) for x in DYNAMIC[p])
        if any(rx.match(p) for rx in patterns):
            return True
        # Path continued at runtime (query string or concatenated id): some route must start with it.
        stem = p[:-1] if p.endswith("X") else p
        stem = stem.rstrip("/")
        return any(rx.pattern.startswith("^" + re.escape(stem)) for rx in patterns) or any(
            pre.startswith(re.escape(stem)) for pre in prefixes)

    checked, broken = 0, []
    for app, root in APPS.items():
        for dirpath, dirs, files in os.walk(os.path.join(REPO, root)):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                if not f.endswith((".ts", ".tsx", ".js", ".jsx")):
                    continue
                fp = os.path.join(dirpath, f)
                for ln, line in enumerate(open(fp, encoding="utf-8", errors="ignore"), 1):
                    for m in CALL.finditer(line):
                        raw = m.group(1)
                        if app == "admin" and raw.startswith("/admin/"):
                            raw = "/api" + raw  # the admin client's base URL ends in /api
                        if not raw.startswith("/api/"):
                            continue
                        raw = re.sub(r"\$\{[^}]*$", "", raw)  # `${cond ? `?q=` : ""}` cut at the "?"
                        p = norm(re.sub(r"\$\{[^}]*\}", "X", raw))
                        p = re.sub(r"X[^/]+$", "X", p)  # `${a}${b}` / `${id}.pdf` tails
                        checked += 1
                        if not exists(p):
                            broken.append(f"{app}: {os.path.relpath(fp, REPO)}:{ln}  {raw}")
    for app, root in WRAPPED.items():
        for dirpath, dirs, files in os.walk(os.path.join(REPO, root)):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                if not f.endswith((".ts", ".tsx")):
                    continue
                fp = os.path.join(dirpath, f)
                for ln, line in enumerate(open(fp, encoding="utf-8", errors="ignore"), 1):
                    for m in WRAPPED_CALL.finditer(line):
                        raw = "/api" + m.group(1)
                        raw = re.sub(r"\$\{[^}]*$", "", raw)
                        p = norm(re.sub(r"\$\{[^}]*\}", "X", raw))
                        p = re.sub(r"X[^/]+$", "X", p)
                        checked += 1
                        if not exists(p):
                            broken.append(f"{app}: {os.path.relpath(fp, REPO)}:{ln}  {m.group(1)}")
    print(f"API call sites checked: {checked}; backend paths: {len(paths)}")
    if broken:
        print("Calls to API paths that don't exist on the backend:")
        print("\n".join(broken))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main_())
