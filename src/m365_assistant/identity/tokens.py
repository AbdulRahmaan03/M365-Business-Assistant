"""The token cache: one MSAL cache file per user, encrypted with Windows DPAPI (msal-extensions).

DPAPI ties the file to this Windows account on this PC, so a copied file is useless elsewhere. The store refuses
to work without encryption rather than fall back to a plain file.
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import msal
from msal_extensions import PersistedTokenCache, build_encrypted_persistence

from m365_assistant.config import REPO_ROOT

TOKEN_CACHE_DIR = REPO_ROOT / "runtime" / "token-cache"


class TokenStoreError(RuntimeError):
    """The token cache can't be encrypted on this machine."""


class TokenStore:
    def __init__(self, folder: Path = TOKEN_CACHE_DIR) -> None:
        self.folder = folder

    def path(self, user_id: UUID) -> Path:
        return self.folder / f"{UUID(str(user_id))}.bin"  # a UUID, so the name can't leave the folder

    def cache(self, user_id: UUID) -> PersistedTokenCache:
        """The user's cache. MSAL reads and writes it through DPAPI, under a file lock."""
        persistence = build_encrypted_persistence(str(self.path(user_id)))
        if not persistence.is_encrypted:
            raise TokenStoreError("The token cache can't be encrypted on this machine, so sign-in is switched off.")
        return PersistedTokenCache(persistence)

    def save(self, user_id: UUID, cache: msal.SerializableTokenCache) -> None:
        """Replace the user's tokens with those in `cache` (from a sign-in)."""
        self.folder.mkdir(parents=True, exist_ok=True)
        persistence = build_encrypted_persistence(str(self.path(user_id)))
        if not persistence.is_encrypted:
            raise TokenStoreError("The token cache can't be encrypted on this machine, so sign-in is switched off.")
        persistence.save(cache.serialize())

    def has_tokens(self, user_id: UUID) -> bool:
        return self.path(user_id).is_file()

    def remove(self, user_id: UUID) -> None:
        """Sign-out: delete the cache file and its lock file."""
        path = self.path(user_id)
        for leftover in (path, path.with_name(path.name + ".lockfile")):
            leftover.unlink(missing_ok=True)
