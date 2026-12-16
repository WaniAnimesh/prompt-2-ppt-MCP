from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Mapping
from urllib.parse import urlsplit

import anyio
import jwt
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl

from .logging_utils import log_event, new_request_id
from .metrics import METRICS


ASYMMETRIC_ALGORITHMS = {
    "RS256", "RS384", "RS512",
    "PS256", "PS384", "PS512",
    "ES256", "ES384", "ES512",
    "EdDSA",
}


def _items(value: str) -> tuple[str, ...]:
    return tuple(item for item in re.split(r"[\s,]+", value.strip()) if item)


def _https_url(name: str, value: str, *, require_mcp_path: bool = False) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError(f"{name} must be an absolute HTTPS URL without query parameters or fragments")
    normalized = value.rstrip("/") if require_mcp_path else value
    if require_mcp_path and not urlsplit(normalized).path.endswith("/mcp"):
        raise ValueError(f"{name} must identify the public MCP endpoint and end with /mcp")
    return normalized


@dataclass(frozen=True)
class RemoteAuthConfig:
    public_url: str
    issuer: str
    jwks_url: str
    audience: str
    algorithms: tuple[str, ...]
    required_scopes: tuple[str, ...]

    @classmethod
    def from_env(cls, environment: Mapping[str, str] | None = None) -> "RemoteAuthConfig | None":
        values = environment if environment is not None else os.environ
        names = {
            "public_url": "LECTUREFORGE_PUBLIC_URL",
            "issuer": "LECTUREFORGE_AUTH_ISSUER",
            "jwks_url": "LECTUREFORGE_AUTH_JWKS_URL",
            "audience": "LECTUREFORGE_AUTH_AUDIENCE",
        }
        present = {field: str(values.get(name, "")).strip() for field, name in names.items()}
        optional_present = any(
            str(values.get(name, "")).strip()
            for name in ("LECTUREFORGE_AUTH_ALGORITHMS", "LECTUREFORGE_AUTH_SCOPES")
        )
        if not any(present.values()) and not optional_present:
            return None
        missing = [names[field] for field, value in present.items() if not value]
        if missing:
            raise ValueError("Remote authentication is partially configured; missing " + ", ".join(missing))

        algorithms = _items(str(values.get("LECTUREFORGE_AUTH_ALGORITHMS", "RS256")))
        if not algorithms or any(algorithm not in ASYMMETRIC_ALGORITHMS for algorithm in algorithms):
            allowed = ", ".join(sorted(ASYMMETRIC_ALGORITHMS))
            raise ValueError(f"LECTUREFORGE_AUTH_ALGORITHMS must use only asymmetric algorithms: {allowed}")
        scopes = _items(str(values.get("LECTUREFORGE_AUTH_SCOPES", "lectureforge:use")))
        if not scopes:
            raise ValueError("LECTUREFORGE_AUTH_SCOPES must contain at least one scope")

        return cls(
            public_url=_https_url("LECTUREFORGE_PUBLIC_URL", present["public_url"], require_mcp_path=True),
            issuer=_https_url("LECTUREFORGE_AUTH_ISSUER", present["issuer"]),
            jwks_url=_https_url("LECTUREFORGE_AUTH_JWKS_URL", present["jwks_url"]),
            audience=present["audience"],
            algorithms=algorithms,
            required_scopes=scopes,
        )

    def auth_settings(self) -> AuthSettings:
        return AuthSettings(
            issuer_url=AnyHttpUrl(self.issuer),
            resource_server_url=AnyHttpUrl(self.public_url),
            required_scopes=list(self.required_scopes),
            validate_token_resource=True,
        )


class JwtTokenVerifier(TokenVerifier):
    """Verify OIDC/OAuth JWT access tokens against an explicit JWKS endpoint."""

    def __init__(self, config: RemoteAuthConfig):
        self.config = config
        self._jwk_client = jwt.PyJWKClient(
            config.jwks_url,
            cache_keys=True,
            max_cached_keys=32,
            cache_jwk_set=True,
            lifespan=300,
            timeout=5,
        )

    def _signing_key(self, token: str):
        return self._jwk_client.get_signing_key_from_jwt(token).key

    async def verify_token(self, token: str) -> AccessToken | None:
        request_id = new_request_id()
        try:
            signing_key = await anyio.to_thread.run_sync(self._signing_key, token)
            claims = jwt.decode(
                token,
                key=signing_key,
                algorithms=list(self.config.algorithms),
                audience=self.config.audience,
                issuer=self.config.issuer,
                leeway=30,
                options={"require": ["exp", "sub"]},
            )
            scopes = self._scopes(claims)
            if not set(self.config.required_scopes).issubset(scopes):
                METRICS.record_auth_failure("auth-insufficient-scope")
                log_event(
                    level="WARNING",
                    event="auth_failed",
                    request_id=request_id,
                    outcome="denied",
                    error_code="auth-insufficient-scope",
                )
                return None
            subject = str(claims["sub"]).strip()
            if not subject:
                METRICS.record_auth_failure("auth-missing-subject")
                log_event(
                    level="WARNING",
                    event="auth_failed",
                    request_id=request_id,
                    outcome="denied",
                    error_code="auth-missing-subject",
                )
                return None
            client_id = str(claims.get("azp") or claims.get("client_id") or subject).strip()
            return AccessToken(
                token=token,
                client_id=client_id,
                scopes=sorted(scopes),
                expires_at=int(claims["exp"]),
                resource=self.config.public_url,
                subject=subject,
                claims=dict(claims),
            )
        except jwt.ExpiredSignatureError:
            error_code = "auth-token-expired"
        except jwt.InvalidAudienceError:
            error_code = "auth-invalid-audience"
        except jwt.InvalidIssuerError:
            error_code = "auth-invalid-issuer"
        except jwt.InvalidSignatureError:
            error_code = "auth-invalid-signature"
        except jwt.InvalidAlgorithmError:
            error_code = "auth-invalid-algorithm"
        except jwt.MissingRequiredClaimError:
            error_code = "auth-missing-claim"
        except jwt.PyJWKClientError:
            error_code = "auth-jwks-error"
        except jwt.PyJWTError:
            error_code = "auth-invalid-token"
        except OSError:
            error_code = "auth-jwks-unreachable"
        except (TypeError, ValueError):
            error_code = "auth-invalid-token"

        METRICS.record_auth_failure(error_code)
        log_event(
            level="WARNING",
            event="auth_failed",
            request_id=request_id,
            outcome="denied",
            error_code=error_code,
        )
        return None

    @staticmethod
    def _scopes(claims: Mapping[str, object]) -> set[str]:
        raw = claims.get("scope", claims.get("scp", []))
        if isinstance(raw, str):
            return set(_items(raw))
        if isinstance(raw, (list, tuple, set)):
            return {str(item) for item in raw if str(item).strip()}
        return set()


__all__ = ["JwtTokenVerifier", "RemoteAuthConfig"]
