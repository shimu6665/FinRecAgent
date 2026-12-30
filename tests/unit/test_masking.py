"""单元测试：脱敏、判重指纹与明文残留检测（T027）。"""

from finrecagent.core.masking import (
    find_leaks,
    fingerprint,
    mask_id_card,
    mask_phone,
    scrub,
    truncate_summary,
    validate_id_card,
    validate_phone,
)

VALID_ID = "11010519491231002X"
VALID_ID_2 = "440524188001010014"


def test_mask_keeps_last_four_only() -> None:
    assert mask_id_card(VALID_ID) == "**************002X"
    assert mask_phone("13800138000") == "*******8000"


def test_mask_matches_database_check_pattern() -> None:
    assert mask_id_card(VALID_ID).startswith("*")
    assert len(mask_id_card(VALID_ID)) == 18


def test_fingerprint_is_stable_and_salt_sensitive() -> None:
    first = fingerprint(VALID_ID, "salt-a")
    assert first == fingerprint(VALID_ID, "salt-a")
    assert first != fingerprint(VALID_ID, "salt-b")
    assert first != fingerprint(VALID_ID_2, "salt-a")
    assert len(first) == 64


def test_validate_rejects_bad_id_checksum() -> None:
    try:
        validate_id_card("110105194912310021")
    except Exception as exc:  # noqa: BLE001 - 断言错误码即可
        assert getattr(exc, "code", "") == "VALIDATION_ERROR"
    else:  # pragma: no cover - 校验位错误必须被拒绝
        raise AssertionError("校验位错误的身份证号不应通过")


def test_validate_phone_rejects_short_number() -> None:
    try:
        validate_phone("1380013800")
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, "code", "") == "VALIDATION_ERROR"
    else:  # pragma: no cover
        raise AssertionError("非 11 位手机号不应通过")


def test_find_leaks_detects_plain_sensitive_fields() -> None:
    payload = {"note": f"客户证件 {VALID_ID}，电话 13800138000"}
    hits = find_leaks(payload)
    assert VALID_ID in hits
    assert "13800138000" in hits


def test_find_leaks_ignores_masked_values() -> None:
    payload = {"idCardMasked": mask_id_card(VALID_ID), "phoneMasked": mask_phone("13800138000")}
    assert find_leaks(payload) == []


def test_scrub_replaces_plain_values() -> None:
    scrubbed = scrub({"text": f"{VALID_ID} / 13800138000"})
    assert VALID_ID not in scrubbed["text"]
    assert "13800138000" not in scrubbed["text"]
    assert find_leaks(scrubbed) == []


def test_truncate_summary_limits_length() -> None:
    assert len(truncate_summary("x" * 600)) == 512
    assert truncate_summary("  多  空格  ") == "多 空格"
