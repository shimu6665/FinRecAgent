"""身份校验：JWKS 校验 JWT 签名，角色取自带签名 claim，不采信调用方自述（FR-036）。"""

from dataclasses import dataclass
from typing import Any

import httpx
import jwt
from jwt import PyJWKSet

from finrecagent.core.config import get_settings
from finrecagent.core.errors import Forbidden

BUSINESS_ROLES = ("profile_writer", "reviewer", "auditor", "risk_admin", "service")


@dataclass(frozen=True)
class Principal:
    """已认证主体。"""

    subject: str
    roles: tuple[str, ...]

    def has_any(self, required: tuple[str, ...]) -> bool:
        return any(role in self.roles for role in required)


_jwks_cache: dict[str, Any] = {}


def _load_jwks() -> PyJWKSet:
    settings = get_settings()
    url = settings.bank_jwt_jwks_url
    cached = _jwks_cache.get(url)
    if cached is None:
        response = httpx.get(url, timeout=5.0)
        response.raise_for_status()
        cached = PyJWKSet.from_dict(response.json())
        _jwks_cache[url] = cached
    assert isinstance(cached, PyJWKSet)
    return cached


def clear_jwks_cache() -> None:
    """清空 JWKS 缓存，供测试切换签发方时使用。"""
    _jwks_cache.clear()


def authenticate(authorization: str | None) -> Principal:
    """校验 Bearer token 并解析出主体与角色。"""
    settings = get_settings()
    if not authorization or not authorization.lower().startswith("bearer "):
        raise Forbidden("缺少 Bearer 令牌")
    token = authorization.split(" ", 1)[1].strip()
    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        keys = _load_jwks()
        signing_key = None
        for candidate in keys.keys:
            if kid is None or candidate.key_id == kid:
                signing_key = candidate.key
                break
        if signing_key is None:
            raise Forbidden("令牌签名密钥未在本服务信任集内")
        payload: dict[str, Any] = jwt.decode(
            token,
            signing_key,
            algorithms=["RS256", "ES256"],
            audience=settings.bank_jwt_audience,
            issuer=settings.bank_jwt_issuer,
            options={"require": ["exp", "sub"]},
        )
    except Forbidden:
        raise
    except jwt.PyJWTError as exc:
        raise Forbidden(f"令牌校验失败：{exc}") from exc

    raw_roles = payload.get(settings.bank_jwt_roles_claim, [])
    roles = (
        tuple(role for role in raw_roles if role in BUSINESS_ROLES)
        if isinstance(raw_roles, list)
        else ()
    )
    return Principal(subject=str(payload["sub"]), roles=roles)
