"""Sign-in and identity linking (04 §3): MSAL auth code + PKCE on localhost, a DPAPI-encrypted token cache per
user, and one-time link codes that tie a Teams user to their Entra account.

Tokens live only in the encrypted cache files under `runtime/token-cache/`: never in the database, logs or
prompts (05 §8).
"""

from m365_assistant.identity.msal_auth import GRAPH_SCOPES, AuthClient, MsalAuth
from m365_assistant.identity.service import LINK_CODE_TTL, SignIn, SignInRefused
from m365_assistant.identity.store import IdentityStore, LinkedUser, PostgresIdentityStore
from m365_assistant.identity.tokens import TOKEN_CACHE_DIR, TokenStore, TokenStoreError

__all__ = [
    "GRAPH_SCOPES",
    "LINK_CODE_TTL",
    "TOKEN_CACHE_DIR",
    "AuthClient",
    "IdentityStore",
    "LinkedUser",
    "MsalAuth",
    "PostgresIdentityStore",
    "SignIn",
    "SignInRefused",
    "TokenStore",
    "TokenStoreError",
]
