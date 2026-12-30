"""测试用 JWT 签发器与 JWKS 服务（替代尚未提供的统一认证方，见 plan 风险 R-4）。"""

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

KID = "test-key-1"


class Issuer:
    """本地 RSA 签发器：生成密钥对、JWKS 与可验签的令牌。"""

    def __init__(self, audience: str = "bank-recommend") -> None:
        self._private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(self._private_key.public_key()))
        jwk.update({"kid": KID, "alg": "RS256", "use": "sig"})
        self.jwks: dict[str, Any] = {"keys": [jwk]}
        self.audience = audience

    def token(
        self,
        subject: str,
        roles: list[str],
        *,
        audience: str | None = None,
        expires_in: int = 300,
        expired: bool = False,
    ) -> str:
        """签发令牌；expired=True 时生成过期令牌，用于验证拒绝路径。"""
        now = datetime.now(tz=UTC)
        offset = -timedelta(seconds=60) if expired else timedelta(seconds=expires_in)
        payload = {
            "sub": subject,
            "roles": roles,
            "aud": audience or self.audience,
            "iat": int(now.timestamp()),
            "exp": int((now + offset).timestamp()),
        }
        return jwt.encode(payload, self._private_key, algorithm="RS256", headers={"kid": KID})


@contextmanager
def serve_jwks(jwks: dict[str, Any]) -> Iterator[str]:
    """在本机随机端口暴露 JWKS，返回其 URL。"""
    body = json.dumps(jwks).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - 遵循 http.server 约定
            if self.path != "/jwks.json":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/jwks.json"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
