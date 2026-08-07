"""Token verification.

Identity is federated: this service verifies tokens, it does not issue them and
it stores no credentials. That is deliberate and it is the single biggest
reduction in blast radius available here — a financial assistant that also holds
passwords is two breaches in one system.

**What is actually checked**, because "we validate the JWT" is where most auth
bugs hide:

- The signature, against the issuer's published JWKS, with the key selected by
  the token's ``kid``.
- ``alg`` against an allow-list. Never the token's own header alone: a token
  claiming ``alg: none``, or an RS256 key reinterpreted as an HS256 secret, are
  both classic forgeries that a naive decode accepts.
- ``iss`` and ``aud`` against configuration. A signature-valid token minted for
  a different application is still not a token for this one.
- ``exp`` and ``nbf``, with a small clock skew allowance.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Optional

import httpx
import jwt
from jwt import PyJWKClient

ALLOWED_ALGORITHMS = ("RS256", "ES256")

# Tolerance for clock drift between us and the issuer. Small on purpose: this
# widens the window in which an expired token is still accepted.
LEEWAY_S = 30


class AuthError(Exception):
    """The token is missing, malformed, expired or not for us."""


@dataclass(frozen=True)
class Principal:
    """A verified caller."""

    subject: str
    issuer: str
    display_name: Optional[str] = None
    scopes: tuple[str, ...] = ()
    expires_at: int = 0

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes


class TokenVerifier:
    """Verifies bearer tokens against an OIDC issuer's JWKS."""

    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        jwks_url: str,
        cache_ttl_s: int = 600,
        http: Optional[httpx.Client] = None,
    ) -> None:
        self._issuer = issuer
        self._audience = audience
        # PyJWKClient caches keys and refetches on an unknown `kid`, which is
        # what makes issuer key rotation a non-event rather than an outage.
        self._jwks = PyJWKClient(jwks_url, cache_keys=True, lifespan=cache_ttl_s)

    def verify(self, token: str) -> Principal:
        """Verify a bearer token and return the caller it identifies.

        Raises:
            AuthError: For every failure mode. The message is deliberately vague
                about which one — telling an unauthenticated caller whether a
                token expired or was signed by the wrong key is free
                reconnaissance.
        """
        if not token:
            raise AuthError("missing token")
        try:
            signing_key = self._jwks.get_signing_key_from_jwt(token)
            claims: dict[str, Any] = jwt.decode(
                token,
                signing_key.key,
                # An allow-list, not the token's own header. This is the line
                # that stops alg:none and RS256→HS256 confusion.
                algorithms=list(ALLOWED_ALGORITHMS),
                audience=self._audience,
                issuer=self._issuer,
                leeway=LEEWAY_S,
                options={
                    "require": ["exp", "iat", "iss", "aud", "sub"],
                    "verify_exp": True,
                    "verify_nbf": True,
                    "verify_iat": True,
                    "verify_aud": True,
                    "verify_iss": True,
                    "verify_signature": True,
                },
            )
        except jwt.PyJWTError as exc:
            raise AuthError("invalid token") from exc

        subject = claims.get("sub")
        if not subject:
            raise AuthError("invalid token")

        return Principal(
            subject=str(subject),
            issuer=str(claims.get("iss", self._issuer)),
            display_name=claims.get("name") or claims.get("email"),
            scopes=tuple(str(claims.get("scope", "")).split()),
            expires_at=int(claims.get("exp", 0)),
        )


class StaticVerifier:
    """A verifier for local development and tests. Never valid in production.

    Exists so the gateway has one code path rather than an ``if settings.dev``
    branch through the auth layer — a branch there is a branch that can be
    reached in production by a misconfiguration.
    """

    def __init__(self, tokens: dict[str, str]) -> None:
        self._tokens = tokens

    def verify(self, token: str) -> Principal:
        subject = self._tokens.get(token)
        if not subject:
            raise AuthError("invalid token")
        return Principal(
            subject=subject,
            issuer="dev",
            display_name=subject,
            expires_at=int(time.time()) + 3600,
        )
