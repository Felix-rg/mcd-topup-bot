"""Verify Google Identity Services credentials using Google's public signing keys."""
import hashlib
import secrets
import time

import httpx
from fastapi import HTTPException
from jose import JWTError, jwt
from sqlalchemy import text


COOKIE = "__Host-lixafa-google"
_keys = {}
_expires = 0.0


async def install_google_schema(engine):
    async with engine.begin() as conn:
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS customer_google_identities (
                subject VARCHAR(255) PRIMARY KEY NOT NULL,
                customer_id INTEGER UNIQUE NOT NULL REFERENCES customer_accounts(id) ON DELETE CASCADE
            )
        """))


def nonce(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


async def _signing_keys():
    global _keys, _expires
    if time.monotonic() < _expires:
        return _keys
    try:
        async with httpx.AsyncClient(timeout=6) as client:
            result = await client.get("https://www.googleapis.com/oauth2/v3/certs")
            result.raise_for_status()
            keys = {
                key["kid"]: key for key in result.json()["keys"]
                if key["kty"] == "RSA" and key["alg"] == "RS256" and key["use"] == "sig"
            }
            if not keys:
                raise ValueError()
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(503, "Google belum bisa dihubungi. Coba lagi nanti.") from None
    _keys, _expires = keys, time.monotonic() + 300
    return keys


async def verify(credential: str, client_id: str, secret: str):
    try:
        header = jwt.get_unverified_header(credential)
        if header.get("alg") != "RS256" or not secret:
            raise ValueError()
        key = (await _signing_keys())[header["kid"]]
        claims = jwt.decode(
            credential, key, algorithms=["RS256"], audience=client_id,
            issuer=("accounts.google.com", "https://accounts.google.com"),
            options={"require_exp": True, "require_iat": True, "require_sub": True,
                     "require_aud": True, "require_iss": True},
        )
        if (claims["aud"] != client_id or claims.get("azp", client_id) != client_id
                or not secrets.compare_digest(claims["nonce"], nonce(secret))
                or claims.get("email_verified") is not True
                or not isinstance(claims.get("email"), str) or not 3 <= len(claims["email"]) <= 255
                or not 1 <= len(claims["sub"]) <= 255
                or not time.time() - 600 <= int(claims["iat"]) <= time.time() + 60):
            raise ValueError()
        return claims
    except (JWTError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise HTTPException(401, "Sesi Google tidak valid atau kedaluwarsa. Silakan masuk lagi.") from None
