import hashlib
import hmac
import os
import time
import uuid
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.db import scoped

bearer = HTTPBearer(auto_error=False)
TOKEN_SECONDS = 3600


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


# Checked when the account doesn't exist, so both failures take the same time.
_NO_ACCOUNT = hash_password("no such account")


def login(company: str, email: str, password: str) -> dict:
    """Checks the password and issues a token. The user lookup itself runs under row-level security."""
    # ponytail: no attempt limit, add one (per account + IP) before putting this on the internet.
    with scoped("", []) as conn:
        tenant = conn.execute("SELECT id FROM tenants WHERE name = %s", (company,)).fetchone()
    row = None
    if tenant:
        with scoped(tenant[0], []) as conn:
            row = conn.execute("SELECT id, roles, password_hash FROM users WHERE email = %s", (email,)).fetchone()
    stored = (row and row[2]) or _NO_ACCOUNT
    ok = hmac.compare_digest(hash_password(password, bytes.fromhex(stored.split("$")[0])), stored)
    if not (ok and row and row[2]):
        raise HTTPException(401, "wrong company, email or password")
    claims = {"sub": str(row[0]), "tenant_id": str(tenant[0]), "roles": row[1], "exp": int(time.time()) + TOKEN_SECONDS}
    return {"token": jwt.encode(claims, os.environ["JWT_SECRET"], algorithm="HS256"),
            "company": company, "email": email, "roles": row[1]}


@dataclass(frozen=True)
class Principal:
    user_id: str
    tenant_id: str
    roles: list[str]


def principal(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> Principal:
    """Identity comes only from a verified token, never from request bodies or headers."""
    if creds is None:
        raise HTTPException(401, "missing bearer token")
    try:
        claims = jwt.decode(creds.credentials, os.environ["JWT_SECRET"], algorithms=["HS256"],
                            options={"require": ["sub", "tenant_id", "roles", "exp"]})
    except jwt.PyJWTError as e:
        raise HTTPException(401, f"invalid token: {e}")
    roles = claims["roles"]
    try:
        uuid.UUID(claims["tenant_id"]), uuid.UUID(claims["sub"])
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(401, "invalid token: tenant_id/sub must be UUIDs")
    if not isinstance(roles, list) or not all(isinstance(r, str) and r and "," not in r for r in roles):
        raise HTTPException(401, "invalid token: roles must be a list of non-empty strings")
    return Principal(claims["sub"], claims["tenant_id"], roles)
