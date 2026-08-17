"""Container entrypoint: resolve the DB DSN, run migrations, then exec uvicorn.

The image runs `python -m stoa.entrypoint`. resolve_database_url() is the unit-tested seam;
the migrate + exec steps are integration-verified via the real container.
"""
from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from urllib.parse import quote

_REQUIRED_PARTS = ("HOST", "NAME", "USER", "PASSWORD")


def resolve_database_url(env: Mapping[str, str]) -> str | None:
    """Return the DSN to use, or None to fall back to the app's config default.

    - If STOA_DATABASE_URL is set, use it verbatim (local/compose path).
    - Else, if all of STOA_DB_{HOST,NAME,USER,PASSWORD} are present, assemble a psycopg DSN
      (STOA_DB_PORT optional, default 5432); user/password are percent-encoded.
    - Else, if none of the parts are present, return None.
    - Else (some but not all parts) raise SystemExit — a misconfigured deploy must fail loud.
    """
    existing = env.get("STOA_DATABASE_URL")
    if existing:
        return existing

    present = {p: env.get(f"STOA_DB_{p}") for p in _REQUIRED_PARTS}
    have = [p for p, v in present.items() if v]
    if not have:
        return None
    missing = [p for p, v in present.items() if not v]
    if missing:
        have_names = ", ".join(f"STOA_DB_{p}" for p in have)
        missing_names = ", ".join(f"STOA_DB_{p}" for p in missing)
        raise SystemExit(
            f"incomplete DB config: have [{have_names}], missing [{missing_names}]"
        )

    user = quote(present["USER"], safe="")
    password = quote(present["PASSWORD"], safe="")
    host = present["HOST"]
    port = env.get("STOA_DB_PORT", "5432")
    name = present["NAME"]
    return f"postgresql+psycopg://{user}:{password}@{host}:{port}/{name}"


def main() -> None:
    dsn = resolve_database_url(os.environ)
    if dsn:
        os.environ["STOA_DATABASE_URL"] = dsn

    # Run migrations (idempotent; alembic.ini + migrations/ are in the image at /app).
    subprocess.run(["alembic", "upgrade", "head"], check=True)

    # Hand off to uvicorn via exec so it becomes PID 1 and receives SIGTERM directly
    # (clean FastAPI lifespan shutdown — cancels the recovery-sweep task).
    os.execvp(
        "uvicorn",
        ["uvicorn", "stoa.asgi:app", "--host", "0.0.0.0", "--port", "8000"],
    )


if __name__ == "__main__":
    main()
