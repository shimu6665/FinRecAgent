"""脱敏、判重指纹与明文残留检测（research D-4、D-5、D-6）。

本模块是所有写入路径的唯一脱敏入口，其他模块不得自行实现掩码或截断。
"""

import hashlib
import hmac
import json
import re
from typing import Any

from finrecagent.core.errors import ValidationFailed

ID_CARD_RE = re.compile(r"(?<![0-9])([0-9]{17}[0-9Xx])(?![0-9])")
PHONE_RE = re.compile(r"(?<![0-9])(1[3-9][0-9]{9})(?![0-9])")

_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK_CODES = "10X98765432"


def validate_phone(raw: str) -> str:
    """校验大陆 11 位手机号，返回规范化后的值。"""
    value = raw.strip()
    if not re.fullmatch(r"1[3-9][0-9]{9}", value):
        raise ValidationFailed(
            "手机号格式不合法",
            fields=[{"field": "basicInfo.phoneNumber", "reason": "须为大陆 11 位手机号"}],
        )
    return value


def validate_id_card(raw: str) -> str:
    """校验 18 位身份证号及其校验位，返回规范化（大写 X）后的值。"""
    value = raw.strip().upper()
    if not re.fullmatch(r"[0-9]{17}[0-9X]", value):
        raise ValidationFailed(
            "身份证号格式不合法",
            fields=[{"field": "basicInfo.idCardNumber", "reason": "须为 18 位身份证号"}],
        )
    total = sum(int(value[i]) * _ID_WEIGHTS[i] for i in range(17))
    if _ID_CHECK_CODES[total % 11] != value[17]:
        raise ValidationFailed(
            "身份证号校验位不合法",
            fields=[{"field": "basicInfo.idCardNumber", "reason": "校验位与号码不匹配"}],
        )
    return value


def mask_id_card(normalized: str) -> str:
    """仅保留后四位，其余以掩码替代。"""
    return "*" * (len(normalized) - 4) + normalized[-4:]


def mask_phone(normalized: str) -> str:
    """仅保留后四位，其余以掩码替代。"""
    return "*" * (len(normalized) - 4) + normalized[-4:]


def fingerprint(value: str, salt: str) -> str:
    """加盐 HMAC-SHA256 指纹，用于判重与取证比对，不可逆。"""
    if not salt:
        raise ValueError("判重指纹盐值不得为空")
    return hmac.new(salt.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()


def _is_masked(token: str) -> bool:
    return "*" in token


def find_leaks(payload: Any) -> list[str]:
    """在任意可序列化对象中查找未脱敏的证件号与手机号，返回命中的片段。"""
    text = (
        payload
        if isinstance(payload, str)
        else json.dumps(payload, ensure_ascii=False, default=str)
    )
    hits: list[str] = []
    for match in ID_CARD_RE.finditer(text):
        token = match.group(1)
        if not _is_masked(token) and _passes_id_checksum(token):
            hits.append(token)
    for match in PHONE_RE.finditer(text):
        hits.append(match.group(1))
    return hits


def _passes_id_checksum(value: str) -> bool:
    upper = value.upper()
    if not re.fullmatch(r"[0-9]{17}[0-9X]", upper):
        return False
    total = sum(int(upper[i]) * _ID_WEIGHTS[i] for i in range(17))
    return _ID_CHECK_CODES[total % 11] == upper[17]


def scrub(payload: Any) -> Any:
    """递归替换文本中的明文证件号与手机号，返回脱敏后的新对象。"""
    if isinstance(payload, dict):
        return {key: scrub(item) for key, item in payload.items()}
    if isinstance(payload, list):
        return [scrub(item) for item in payload]
    if isinstance(payload, str):
        scrubbed = ID_CARD_RE.sub(lambda m: mask_id_card(m.group(1)), payload)
        return PHONE_RE.sub(lambda m: mask_phone(m.group(1)), scrubbed)
    return payload


def truncate_summary(text: str, limit: int = 512) -> str:
    """生成摘要：先由调用方脱敏，再截断到上限。"""
    compact = " ".join(text.split())
    return compact[:limit]


def mask_and_guard(payload: Any) -> Any:
    """统一的入库前守卫：扫描明文，命中即拒绝（不做静默替换）。

    调用方必须先完成脱敏；本函数只负责拦截与告警，避免把上游缺陷掩盖成「看起来已脱敏」。
    """
    leaks = find_leaks(payload)
    if leaks:
        from finrecagent.core.errors import SensitiveLeakDetected

        raise SensitiveLeakDetected(
            "审计内容中检出未脱敏的敏感字段，写入被拒绝",
            detail={"hitCount": len(leaks)},
        )
    return payload
