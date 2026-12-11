"""Who is calling? Three modes, chosen by configuration:

* JWKS  (`REFRACT_AUTH_JWKS_URL`)  - Supabase asymmetric signing keys (RS256/ES256), verified offline.
* secret (`REFRACT_AUTH_JWT_SECRET`) - HS256 shared secret (Supabase legacy / tests).
* dev   (neither)                    - one local "dev" user, so a fresh checkout just runs. Refused in production.

The token's `sub` maps to exactly one workspace; every store/dashboard query is scoped by it. Plain JWT verification
only, so leaving Supabase for any OIDC provider is configuration, not code."""
import hashlib
import logging
from dataclasses import dataclass
from functools import lru_cache

import jwt
from fastapi import Header, HTTPException

from ..config import settings
from ..db import ensure_workspace

log = logging.getLogger(__name__)
DEV_USER = "dev"
DEV_WORKSPACE = "ws_dev"


@dataclass(frozen=True)
class Principal:
    user_id: str
    workspace_id: str


def auth_mode() -> str:
    if settings.auth_jwks_url:
        return "jwks"
    if settings.auth_jwt_secret:
        return "secret"
    return "dev"


def check_startup() -> None:
    if auth_mode() == "dev":
        if settings.env == "production":
            raise RuntimeError("REFRACT_ENV=production requires REFRACT_AUTH_JWKS_URL or REFRACT_AUTH_JWT_SECRET")
        log.warning("auth: DEV MODE. Every request is the same local user. Set REFRACT_AUTH_JWKS_URL (or "
                    "REFRACT_AUTH_JWT_SECRET) before exposing this API to anyone else.")


def workspace_for(user_id: str) -> str:
    return "ws_" + hashlib.sha256(user_id.encode()).hexdigest()[:24]


@lru_cache(maxsize=4)
def _jwks(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


def _decode(token: str) -> dict:
    opts = {"require": ["exp", "sub"]}
    kw: dict = {"audience": settings.auth_audience, "options": opts}
    if settings.auth_issuer:
        kw["issuer"] = settings.auth_issuer
    if settings.auth_jwks_url:
        key = _jwks(settings.auth_jwks_url).get_signing_key_from_jwt(token).key
        return jwt.decode(token, key, algorithms=["RS256", "ES256", "EdDSA"], **kw)
    return jwt.decode(token, settings.auth_jwt_secret, algorithms=["HS256"], **kw)


def verify_token(token: str) -> Principal:
    try:
        claims = _decode(token)
    except (jwt.PyJWTError, ValueError) as e:  # bad signature, expired, wrong audience, unreachable JWKS...
        raise HTTPException(status_code=401, detail="invalid or expired token",
                            headers={"WWW-Authenticate": "Bearer"}) from e
    uid = str(claims["sub"])
    ws = workspace_for(uid)
    ensure_workspace(ws, owner=uid)
    return Principal(uid, ws)


def principal(authorization: str | None = Header(default=None)) -> Principal:
    mode = auth_mode()
    if mode == "dev":
        ensure_workspace(DEV_WORKSPACE, owner=DEV_USER)
        return Principal(DEV_USER, DEV_WORKSPACE)
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="sign in required", headers={"WWW-Authenticate": "Bearer"})
    return verify_token(authorization[7:].strip())
