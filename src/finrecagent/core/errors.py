"""统一错误码与异常到 HTTP 的映射（契约见 contracts/openapi.yaml 的 Error）。"""

from typing import Any


class AppError(Exception):
    """业务异常基类：携带稳定错误码、HTTP 状态与可选字段级原因。"""

    code: str = "INTERNAL_ERROR"
    status_code: int = 500

    def __init__(
        self,
        message: str,
        *,
        fields: list[dict[str, str]] | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.fields = fields or []
        self.detail = detail or {}


class ValidationFailed(AppError):
    code = "VALIDATION_ERROR"
    status_code = 400


class DuplicateCustomer(AppError):
    code = "DUPLICATE_CUSTOMER"
    status_code = 409


class RiskLevelNotAccepted(AppError):
    code = "RISK_LEVEL_NOT_ACCEPTED"
    status_code = 422


class RiskMappingMissing(AppError):
    code = "RISK_MAPPING_MISSING"
    status_code = 400


class ProfileVersionConflict(AppError):
    code = "PROFILE_VERSION_CONFLICT"
    status_code = 409


class CustomerNotFound(AppError):
    code = "CUSTOMER_NOT_FOUND"
    status_code = 404


class InvalidTimeRange(AppError):
    code = "INVALID_TIME_RANGE"
    status_code = 400


class SensitiveLeakDetected(AppError):
    code = "SENSITIVE_LEAK_DETECTED"
    status_code = 422


class AuditUnavailable(AppError):
    code = "AUDIT_UNAVAILABLE"
    status_code = 503


class Forbidden(AppError):
    code = "FORBIDDEN"
    status_code = 403
