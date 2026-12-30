"""单元测试：日志与异常信息不含 PII（T056、SC-010）。"""

import json
import logging

import pytest

from finrecagent.core.errors import SensitiveLeakDetected
from finrecagent.core.masking import mask_and_guard, scrub

VALID_ID = "11010519491231002X"
VALID_PHONE = "13800138000"


def test_leak_error_does_not_echo_plaintext() -> None:
    with pytest.raises(SensitiveLeakDetected) as excinfo:
        mask_and_guard({"note": f"客户 {VALID_ID}，电话 {VALID_PHONE}"})

    rendered = f"{excinfo.value.message}{json.dumps(excinfo.value.detail, ensure_ascii=False)}"
    assert VALID_ID not in rendered
    assert VALID_PHONE not in rendered
    assert excinfo.value.detail["hitCount"] >= 1


def test_scrubbed_log_payload_has_no_pii(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("finrecagent.test")
    raw = {"event": "profile_query_failed", "detail": f"{VALID_ID} / {VALID_PHONE}"}

    with caplog.at_level(logging.WARNING):
        logger.warning("请求处理失败：%s", scrub(raw))

    assert VALID_ID not in caplog.text
    assert VALID_PHONE not in caplog.text
    assert "profile_query_failed" in caplog.text


def test_scrub_keeps_last_four_for_troubleshooting(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("finrecagent.test")
    with caplog.at_level(logging.INFO):
        logger.info("客户标识：%s", scrub({"idCard": VALID_ID}))
    assert VALID_ID[-4:] in caplog.text
    assert VALID_ID not in caplog.text
