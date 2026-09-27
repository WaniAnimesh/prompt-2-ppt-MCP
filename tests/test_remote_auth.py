from __future__ import annotations

import time
import unittest

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from compiler.app.remote_auth import JwtTokenVerifier, RemoteAuthConfig


class RemoteAuthConfigTests(unittest.TestCase):
    def test_absent_configuration_keeps_local_mode(self):
        self.assertIsNone(RemoteAuthConfig.from_env({}))

    def test_complete_configuration_is_normalized(self):
        config = RemoteAuthConfig.from_env(
            {
                "LECTUREFORGE_PUBLIC_URL": "https://mcp.example.com/mcp/",
                "LECTUREFORGE_AUTH_ISSUER": "https://issuer.example.com/",
                "LECTUREFORGE_AUTH_JWKS_URL": "https://issuer.example.com/.well-known/jwks.json",
                "LECTUREFORGE_AUTH_AUDIENCE": "https://mcp.example.com/mcp",
                "LECTUREFORGE_AUTH_SCOPES": "openid, lectureforge:use",
            }
        )
        self.assertIsNotNone(config)
        assert config is not None
        self.assertEqual("https://mcp.example.com/mcp", config.public_url)
        self.assertEqual("https://issuer.example.com/", config.issuer)
        self.assertEqual(("openid", "lectureforge:use"), config.required_scopes)

    def test_partial_or_unsafe_configuration_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "partially configured"):
            RemoteAuthConfig.from_env({"LECTUREFORGE_PUBLIC_URL": "https://mcp.example.com/mcp"})
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            RemoteAuthConfig.from_env(
                {
                    "LECTUREFORGE_PUBLIC_URL": "http://mcp.example.com/mcp",
                    "LECTUREFORGE_AUTH_ISSUER": "https://issuer.example.com",
                    "LECTUREFORGE_AUTH_JWKS_URL": "https://issuer.example.com/jwks",
                    "LECTUREFORGE_AUTH_AUDIENCE": "lectureforge",
                }
            )
        with self.assertRaisesRegex(ValueError, "asymmetric"):
            RemoteAuthConfig.from_env(
                {
                    "LECTUREFORGE_PUBLIC_URL": "https://mcp.example.com/mcp",
                    "LECTUREFORGE_AUTH_ISSUER": "https://issuer.example.com",
                    "LECTUREFORGE_AUTH_JWKS_URL": "https://issuer.example.com/jwks",
                    "LECTUREFORGE_AUTH_AUDIENCE": "lectureforge",
                    "LECTUREFORGE_AUTH_ALGORITHMS": "HS256",
                }
            )


class JwtTokenVerifierTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.config = RemoteAuthConfig(
            public_url="https://mcp.example.com/mcp",
            issuer="https://issuer.example.com",
            jwks_url="https://issuer.example.com/.well-known/jwks.json",
            audience="https://mcp.example.com/mcp",
            algorithms=("RS256",),
            required_scopes=("lectureforge:use",),
        )
        self.verifier = JwtTokenVerifier(self.config)
        self.verifier._signing_key = lambda _: self.private_key.public_key()  # type: ignore[method-assign]

    def token(self, **overrides: object) -> str:
        claims: dict[str, object] = {
            "iss": self.config.issuer,
            "aud": self.config.audience,
            "sub": "user-123",
            "azp": "client-456",
            "scope": "openid lectureforge:use",
            "exp": int(time.time()) + 300,
        }
        claims.update(overrides)
        return jwt.encode(claims, self.private_key, algorithm="RS256")

    async def test_valid_token_returns_stable_principal(self):
        access_token = await self.verifier.verify_token(self.token())
        self.assertIsNotNone(access_token)
        assert access_token is not None
        self.assertEqual("user-123", access_token.subject)
        self.assertEqual("client-456", access_token.client_id)
        self.assertIn("lectureforge:use", access_token.scopes)

    async def test_wrong_audience_or_missing_scope_is_rejected(self):
        self.assertIsNone(await self.verifier.verify_token(self.token(aud="somewhere-else")))
        self.assertIsNone(await self.verifier.verify_token(self.token(scope="openid")))


if __name__ == "__main__":
    unittest.main()
