"""Verify assertions from Google Identity-Aware Proxy for the planner gateway."""
import asyncio
import time

import httpx
import jwt

IAP_HEADER = "x-goog-iap-jwt-assertion"
IAP_ISSUER = "https://cloud.google.com/iap"
IAP_JWKS = "https://www.gstatic.com/iap/verify/public_key-jwk"


class IAPKeys:
    def __init__(self, transport=None):
        self.transport = transport
        self.keys = {}
        self.expires = 0
        self.retry_after = 0
        self.lock = asyncio.Lock()

    async def get(self, kid):
        if time.monotonic() < self.expires:
            return self.keys.get(kid)
        async with self.lock:
            now = time.monotonic()
            if now < self.expires:
                return self.keys.get(kid)
            if now < self.retry_after:
                return None
            self.retry_after = now + 10
            try:
                async with httpx.AsyncClient(
                    timeout=3.0, trust_env=False, follow_redirects=False, transport=self.transport,
                ) as client:
                    response = await client.get(IAP_JWKS)
                response.raise_for_status()
                payload = response.json()
                keys = payload.get("keys") if isinstance(payload, dict) else None
                if not isinstance(keys, list) or not all(isinstance(key, dict) for key in keys):
                    return None
                keys = jwt.PyJWKSet.from_dict(payload).keys
            except (httpx.HTTPError, jwt.PyJWTError, TypeError, ValueError):
                return None
            self.keys = {key.key_id: key.key for key in keys if key.algorithm_name == "ES256"}
            self.expires = time.monotonic() + 60
            return self.keys.get(kid)


async def iap_subject(assertion, audience, keys):
    if not assertion or len(assertion) > 8192:
        return None
    try:
        header = jwt.get_unverified_header(assertion)
        kid = header.get("kid")
        if header.get("alg") != "ES256" or not isinstance(kid, str) or not 1 <= len(kid) <= 128:
            return None
        key = await keys.get(kid)
        if key is None:
            return None
        claims = jwt.decode(
            assertion, key, algorithms=["ES256"], issuer=IAP_ISSUER, audience=audience, leeway=30,
            options={"require": ["iss", "aud", "sub", "iat", "exp"], "strict_aud": True},
        )
        issued, expires = claims["iat"], claims["exp"]
        if type(issued) is int and type(expires) is int and 0 < expires - issued <= 660:
            return claims["sub"]
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError):
        pass
    return None
