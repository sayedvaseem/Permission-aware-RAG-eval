"""Mock login and signed tokens (JWT).

This is a DEMO identity layer. It answers one question for the rest of the system:
"who is making this request?" and it answers it from a signed token, never from
anything the user typed into a question.

    login (email + password)  ->  signed token  ->  every request carries the token
    server verifies signature + expiry  ->  user_id  ->  SpiceDB permission checks

In a real company, a provider such as Keycloak, Auth0 or Descope would issue the
tokens. Only authenticate() would be replaced; verify_token() would then check the
provider's signature instead of ours.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Deque, Dict, Optional, Set

import jwt  # PyJWT
from dotenv import load_dotenv


# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------

load_dotenv()

GROUND_TRUTH_PATH = Path(os.getenv("GROUND_TRUTH_PATH", "data/ground_truth.json"))
JWT_ALGORITHM = "HS256"      # the ONLY algorithm we accept when verifying
JWT_ISSUER = "secure-rag-demo"
MIN_SECRET_LENGTH = 32

logger = logging.getLogger("enterprise-rag")

LOGIN_MAX_ATTEMPTS = int(os.getenv("LOGIN_MAX_ATTEMPTS", "20"))
LOGIN_WINDOW_SECONDS = int(os.getenv("LOGIN_WINDOW_SECONDS", "60"))

_auth_lock = threading.Lock()
_login_attempts: Dict[str, Deque[float]] = defaultdict(deque)
_revoked_jtis: Set[str] = set()


class AuthenticationError(Exception):
    """Login failed or a token could not be trusted. Callers must deny access."""


class RateLimitExceeded(Exception):
    """Too many login attempts within the sliding window."""


@dataclass(frozen=True)
class Identity:
    """A verified user. user_id is the SpiceDB user ID (for example 'chen')."""
    user_id: str
    email: str
    name: str


# -----------------------------------------------------------------------------
# 1. Settings that must be present
# -----------------------------------------------------------------------------

def _jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET", "")
    if len(secret) < MIN_SECRET_LENGTH:
        raise RuntimeError(
            f"JWT_SECRET must be set in .env and be at least {MIN_SECRET_LENGTH} characters. "
            'Generate one with: python -c "import secrets; print(secrets.token_hex(32))"'
        )
    return secret


def _demo_password() -> str:
    password = os.getenv("DEMO_PASSWORD", "")
    if not password:
        raise RuntimeError("DEMO_PASSWORD must be set in .env (a shared password for the demo users).")
    return password


def check_configuration() -> None:
    """Fail at startup, with a clear message, instead of on the first request."""
    _jwt_secret()
    _demo_password()


def token_lifetime() -> timedelta:
    return timedelta(minutes=int(os.getenv("TOKEN_LIFETIME_MINUTES", "30")))


# -----------------------------------------------------------------------------
# 2. The user directory (the demo company's employees)
# -----------------------------------------------------------------------------

def load_directory() -> Dict[str, Identity]:
    """user_id -> Identity, read from the ground truth file."""
    users = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))["users"]
    return {
        user_id: Identity(user_id=user_id, email=info["email"].lower(), name=info["name"])
        for user_id, info in users.items()
    }


def _find_by_email(email: str) -> Optional[Identity]:
    email = email.strip().lower()
    for identity in load_directory().values():
        if identity.email == email:
            return identity
    return None


# -----------------------------------------------------------------------------
# 3. Login: check credentials, issue a token
# -----------------------------------------------------------------------------

def authenticate(email: str, password: str) -> Identity:
    """Check the email and password. The error message is the same whether the email
    or the password is wrong, so an attacker cannot learn which emails exist."""
    identity = _find_by_email(email)

    # Always run the password comparison, even for unknown emails, so both cases
    # take the same time.
    password_ok = hmac.compare_digest(password.encode("utf-8"), _demo_password().encode("utf-8"))

    if identity is None or not password_ok:
        logger.warning("Failed login attempt for %r", email)
        raise AuthenticationError("Invalid email or password")
    return identity


def check_login_rate_limit(key: str) -> None:
    """Enforce a per-key sliding-window rate limit on login attempts."""
    if LOGIN_MAX_ATTEMPTS <= 0 or LOGIN_WINDOW_SECONDS <= 0:
        return
    now = time.monotonic()
    cutoff = now - LOGIN_WINDOW_SECONDS
    with _auth_lock:
        bucket = _login_attempts[key]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= LOGIN_MAX_ATTEMPTS:
            raise RateLimitExceeded("Too many login attempts. Please wait and try again.")
        bucket.append(now)


def reset_auth_state() -> None:
    """Clear in-memory rate-limit buckets and revoked tokens (mainly for tests)."""
    with _auth_lock:
        _login_attempts.clear()
        _revoked_jtis.clear()


def create_token(identity: Identity) -> str:
    """Create a signed token that says 'this is <user_id>' and expires soon."""
    now = datetime.now(timezone.utc)
    claims = {
        "sub": identity.user_id,
        "iss": JWT_ISSUER,
        "iat": now,
        "exp": now + token_lifetime(),
        "jti": secrets.token_hex(12),
    }
    return jwt.encode(claims, _jwt_secret(), algorithm=JWT_ALGORITHM)


def revoke_token(token: str) -> None:
    """Revoke a valid token immediately (in-memory blocklist by jti)."""
    try:
        claims = jwt.decode(
            token,
            _jwt_secret(),
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            options={"require": ["exp", "iat", "sub", "iss"]},
        )
    except jwt.PyJWTError:
        return
    jti = claims.get("jti")
    if jti:
        with _auth_lock:
            _revoked_jtis.add(str(jti))


# -----------------------------------------------------------------------------
# 4. Verify a token on every request
# -----------------------------------------------------------------------------

def verify_token(token: str) -> Identity:
    """Return the verified user, or raise AuthenticationError.

    Rejects: wrong signature, expired, missing claims, wrong issuer, revoked jti,
    and any algorithm other than HS256 (this blocks the 'alg: none' trick).
    """
    try:
        claims = jwt.decode(
            token,
            _jwt_secret(),
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            options={"require": ["exp", "iat", "sub", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid or expired token") from exc

    jti = claims.get("jti")
    with _auth_lock:
        if jti and str(jti) in _revoked_jtis:
            raise AuthenticationError("Token has been revoked")

    # A correctly signed token for someone who no longer exists must not work.
    identity = load_directory().get(str(claims["sub"]))
    if identity is None:
        raise AuthenticationError("Invalid or expired token")
    return identity
