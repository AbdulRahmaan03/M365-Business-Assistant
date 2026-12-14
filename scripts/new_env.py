"""Create .env from .env.example, with random database passwords.

Usage (from the repository folder):  python scripts/new_env.py

It never overwrites an existing .env and never prints a password. Fill in the remaining values
(IT's IDs and secret, the bake-off models) by editing .env afterwards.
"""

from __future__ import annotations

import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE, TARGET = ROOT / ".env.example", ROOT / ".env"


def main() -> int:
    if TARGET.exists():
        print(".env already exists; nothing changed.")
        return 1
    owner, app_rw, app_maint = (secrets.token_urlsafe(24) for _ in range(3))
    lines = []
    for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line.startswith("POSTGRES_PASSWORD="):
            line = f"POSTGRES_PASSWORD={owner}"
        elif line.startswith("DATABASE_URL="):
            line = f"DATABASE_URL=postgresql://app_rw:{app_rw}@127.0.0.1:5432/assistant"
        elif line.startswith("DATABASE_MAINT_URL="):
            line = f"DATABASE_MAINT_URL=postgresql://app_maint:{app_maint}@127.0.0.1:5432/assistant"
        lines.append(line)
    TARGET.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if sys.platform == "win32":
        # Only the current Windows user can read or change the file.
        user = subprocess.run(["whoami"], capture_output=True, text=True, check=True).stdout.strip()  # noqa: S607
        subprocess.run(  # noqa: S603
            ["icacls", str(TARGET), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],  # noqa: S607
            check=True,
            capture_output=True,
        )
    print("Created .env with random database passwords (access limited to you).")
    print("Next: edit .env for anything else you need, then run: docker compose up -d db")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
