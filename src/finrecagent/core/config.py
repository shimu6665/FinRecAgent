"""运行配置：全部来自环境变量，任何敏感项都不得有明文兜底（宪法第九条）。"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """服务配置。

    必填项缺失时构造即失败，服务不会以「空口令」或「默认密钥」启动。
    """

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    bank_env: str = Field(default="local", alias="BANK_ENV")
    bank_db_schema: str = Field(default="bank", alias="BANK_DB_SCHEMA")
    bank_db_dsn: str = Field(alias="BANK_DB_DSN")
    bank_id_fingerprint_salt: str = Field(alias="BANK_ID_FINGERPRINT_SALT")
    bank_jwt_jwks_url: str = Field(alias="BANK_JWT_JWKS_URL")
    bank_jwt_audience: str = Field(alias="BANK_JWT_AUDIENCE")
    bank_jwt_roles_claim: str = Field(default="roles", alias="BANK_JWT_ROLES_CLAIM")
    bank_jwt_issuer: str | None = Field(default=None, alias="BANK_JWT_ISSUER")
    bank_otlp_endpoint: str | None = Field(default=None, alias="BANK_OTLP_ENDPOINT")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """返回进程级配置单例。"""
    return Settings()


def reset_settings_cache() -> None:
    """清空配置缓存，仅供测试在同一进程内切换环境变量时使用。"""
    get_settings.cache_clear()
