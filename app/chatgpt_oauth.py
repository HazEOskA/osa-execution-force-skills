"""OAuth 2.1 resource-server support for the OSA Runtime ChatGPT plugin.

The plugin is a resource server only. Authorization, login, consent, PKCE and
client registration belong to an external OAuth/OIDC provider. This module
validates bearer JWTs against that provider's JWKS and fails closed on incomplete
or invalid configuration.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlparse

import jwt
from jwt import PyJWKClient
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl

_DEFAULT_SCOPE = "osa.runtime"
_DEFAULT_ALGORITHMS = ("RS256",)
_ALLOWED_ALGORITHMS = frozenset(
    {
        "RS256",
        "RS384",
        "RS512",
        "PS256",
        "PS384",
        "PS512",
        "ES256",
        "ES384",
        "ES512",
        "EdDSA",
    }
)


@dataclass(frozen=True, slots=True)
class OAuthResourceConfig:
    issuer_url: str
    resource_url: str
    jwks_url: str
    audience: str
    required_scopes: tuple[str, ...]
    algorithms: tuple[str, ...]

    def auth_settings(self) -> AuthSettings:
        return AuthSettings(
            issuer_url=AnyHttpUrl(self.issuer_url),
            resource_server_url=AnyHttpUrl(self.resource_url),
            required_scopes=list(self.required_scopes),
        )


def _split_values(raw: str) -> tuple[str, ...]:
    return tuple(value for value in re.split(r"[\s,]+", raw.strip()) if value)


def _https_url(name: str, value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise RuntimeError(f"{name} musi być pełnym adresem HTTPS")
    if parsed.username or parsed.password or parsed.fragment:
        raise RuntimeError(f"{name} zawiera niedozwolone elementy URL")
    return value.rstrip("/") if parsed.path in {"", "/"} else value.rstrip("/")


def load_oauth_config(
    environ: Mapping[str, str] | None = None,
    *,
    required: bool = False,
) -> OAuthResourceConfig | None:
    env = os.environ if environ is None else environ
    issuer = env.get("OSA_OAUTH_ISSUER_URL", "").strip()
    resource = env.get("OSA_OAUTH_RESOURCE_URL", "").strip()
    jwks = env.get("OSA_OAUTH_JWKS_URL", "").strip()

    present = [bool(issuer), bool(resource), bool(jwks)]
    if not any(present):
        if required:
            raise RuntimeError(
                "ChatGPT HTTP MCP wymaga OSA_OAUTH_ISSUER_URL, OSA_OAUTH_RESOURCE_URL i OSA_OAUTH_JWKS_URL"
            )
        return None
    if not all(present):
        raise RuntimeError(
            "Niepełna konfiguracja OAuth: ustaw jednocześnie OSA_OAUTH_ISSUER_URL, "
            "OSA_OAUTH_RESOURCE_URL i OSA_OAUTH_JWKS_URL"
        )

    issuer = _https_url("OSA_OAUTH_ISSUER_URL", issuer)
    resource = _https_url("OSA_OAUTH_RESOURCE_URL", resource)
    jwks = _https_url("OSA_OAUTH_JWKS_URL", jwks)

    audience = env.get("OSA_OAUTH_AUDIENCE", "").strip() or resource
    scopes = _split_values(env.get("OSA_OAUTH_REQUIRED_SCOPES", _DEFAULT_SCOPE))
    if not scopes:
        raise RuntimeError("OSA_OAUTH_REQUIRED_SCOPES nie może być puste")

    algorithms = _split_values(env.get("OSA_OAUTH_ALGORITHMS", ",".join(_DEFAULT_ALGORITHMS)))
    if not algorithms or any(algorithm not in _ALLOWED_ALGORITHMS for algorithm in algorithms):
        raise RuntimeError(
            "OSA_OAUTH_ALGORITHMS zawiera niedozwolony algorytm; "
            "dozwolone są wyłącznie asymetryczne algorytmy JWT"
        )

    return OAuthResourceConfig(
        issuer_url=issuer,
        resource_url=resource,
        jwks_url=jwks,
        audience=audience,
        required_scopes=scopes,
        algorithms=algorithms,
    )


def extract_scopes(claims: Mapping[str, object]) -> tuple[str, ...]:
    raw_scope = claims.get("scope")
    if isinstance(raw_scope, str):
        return _split_values(raw_scope)

    raw_scp = claims.get("scp")
    if isinstance(raw_scp, str):
        return _split_values(raw_scp)
    if isinstance(raw_scp, list):
        return tuple(str(value) for value in raw_scp if str(value).strip())
    return ()


class OidcJwtTokenVerifier(TokenVerifier):
    """Verify OAuth access-token JWTs against an external provider's JWKS."""

    def __init__(self, config: OAuthResourceConfig) -> None:
        self.config = config
        self._jwks = PyJWKClient(config.jwks_url, cache_jwk_set=True, lifespan=300)

    def _decode(self, token: str) -> dict[str, object]:
        signing_key = self._jwks.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=list(self.config.algorithms),
            audience=self.config.audience,
            issuer=self.config.issuer_url,
            options={"require": ["iss", "aud", "exp"]},
        )
        if not isinstance(claims, dict):
            raise jwt.InvalidTokenError("JWT payload must be an object")
        return claims

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token:
            return None
        try:
            claims = await asyncio.to_thread(self._decode, token)
            scopes = extract_scopes(claims)
            if not set(self.config.required_scopes).issubset(scopes):
                return None

            expires_at = claims.get("exp")
            if not isinstance(expires_at, (int, float)):
                return None

            subject = claims.get("sub")
            client_id = claims.get("client_id") or claims.get("azp") or subject
            if not isinstance(client_id, str) or not client_id.strip():
                return None

            return AccessToken(
                token=token,
                client_id=client_id,
                scopes=list(scopes),
                expires_at=int(expires_at),
                resource=self.config.resource_url,
                subject=subject if isinstance(subject, str) else None,
                claims={"iss": self.config.issuer_url},
            )
        except (jwt.PyJWTError, OSError, ValueError):
            return None


def oauth_security_schemes(config: OAuthResourceConfig | None) -> list[dict[str, object]]:
    if config is None:
        return [{"type": "noauth"}]
    return [{"type": "oauth2", "scopes": list(config.required_scopes)}]
