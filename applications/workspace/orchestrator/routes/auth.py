"""Authentication — supports Entra ID JWT, pre-minted tokens, and admin token.

Auth resolution order:
1. Try JWT validation (Entra ID)
2. Try pre-minted token lookup
3. Try admin token comparison
"""
import logging
import os

import jwt as pyjwt
from fastapi import HTTPException, Request

logger = logging.getLogger("ws-orchestrator.auth")

# Entra ID configuration
TENANT_ID = os.environ.get("AZURE_TENANT_ID", "")
CLIENT_ID = os.environ.get("WS_ENTRA_CLIENT_ID", "")  # App Registration client ID
JWKS_URL = (
    f"https://login.microsoftonline.com/{TENANT_ID}/discovery/v2.0/keys"
    if TENANT_ID
    else ""
)

# Cache for JWKS keys
_jwks_client = None


def _get_jwks_client():
    global _jwks_client
    if _jwks_client is None and JWKS_URL:
        _jwks_client = pyjwt.PyJWKClient(JWKS_URL, cache_jwk_set=True, lifespan=3600)
    return _jwks_client


def _validate_jwt(token: str) -> dict | None:
    """Validate an Entra ID JWT token. Returns claims dict or None."""
    if not TENANT_ID or not CLIENT_ID:
        return None

    client = _get_jwks_client()
    if client is None:
        return None

    try:
        signing_key = client.get_signing_key_from_jwt(token)
        claims = pyjwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=[CLIENT_ID, f"api://{CLIENT_ID}"],
            issuer=f"https://login.microsoftonline.com/{TENANT_ID}/v2.0",
        )
        return claims
    except Exception as e:
        logger.debug("JWT validation failed: %s", e)
        return None


async def verify_token(request: Request):
    """Verify auth token — accepts JWT, pre-minted token, or admin token."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or invalid Authorization header"
        )

    token = auth_header[7:]

    # 1. Try Entra ID JWT
    claims = _validate_jwt(token)
    if claims is not None:
        request.state.auth_type = "entra_id"
        request.state.auth_identity = claims.get(
            "preferred_username", claims.get("sub", "unknown")
        )
        return

    # 2. Try pre-minted token (persistent TokenStore)
    token_store = getattr(request.app.state, "token_store", None)
    if token_store is not None:
        # Validate without task scope check — scope is checked contextually
        # in endpoints that need it (e.g. session creation).
        token_record = token_store.validate_token(token, task_id=None)
        if token_record is not None:
            request.state.auth_type = "bearer_token"
            request.state.auth_identity = (
                f"token:{token_record['task_ids'] or 'all'}"
            )
            request.state.token_task_ids = token_record["task_ids"]
            request.state.token_admin = token_record.get("admin", False)
            # Store the raw token string so session creation can do scope checks
            request.state.bearer_token = token
            return

    # 3. Try admin token
    admin_token = os.environ.get("WS_ADMIN_TOKEN", "")
    if admin_token and token == admin_token:
        request.state.auth_type = "admin"
        request.state.auth_identity = "admin"
        return

    raise HTTPException(status_code=401, detail="Invalid token")


async def verify_task_admin(request: Request):
    """Verify task admin access — allows global admin, Entra ID, or bearer tokens with admin flag.

    Calls verify_token first to resolve auth, then checks for admin privilege.
    """
    await verify_token(request)

    auth_type = getattr(request.state, "auth_type", None)

    # Global admin and Entra ID always have admin access
    if auth_type in ("admin", "entra_id"):
        return

    # Bearer tokens need the admin flag
    if auth_type == "bearer_token":
        token_admin = getattr(request.state, "token_admin", False)
        if token_admin:
            return
        raise HTTPException(
            status_code=403, detail="Admin access required for this operation"
        )

    raise HTTPException(status_code=403, detail="Admin access required")


async def verify_admin_token(request: Request):
    """Verify admin token only — for token management endpoints."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or invalid Authorization header"
        )

    token = auth_header[7:]
    admin_token = os.environ.get("WS_ADMIN_TOKEN", "")

    if not admin_token:
        logger.warning("WS_ADMIN_TOKEN not configured -- rejecting admin requests")
        raise HTTPException(
            status_code=500, detail="Admin authentication not configured"
        )

    # Also accept valid Entra ID tokens for admin operations
    claims = _validate_jwt(token)
    if claims is not None:
        return

    if token != admin_token:
        raise HTTPException(status_code=403, detail="Admin access required")
