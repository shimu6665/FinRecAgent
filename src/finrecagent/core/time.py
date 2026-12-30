"""时间口径：统一以 UTC 存写，对外输出 ISO 8601；请求侧缺时区时按 Asia/Shanghai 解释。"""

from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

LOCAL_ZONE = ZoneInfo("Asia/Shanghai")


def utc_now() -> datetime:
    """当前 UTC 时间（带时区）。"""
    return datetime.now(tz=UTC)


def to_iso(value: datetime) -> str:
    """输出带 Z 的 ISO 8601 字符串。"""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def interpret_tz_naive(value: datetime) -> datetime:
    """缺时区的时间按 Asia/Shanghai 解释后再转 UTC。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=LOCAL_ZONE).astimezone(UTC)
    return value.astimezone(UTC)


def day_start_utc(value: datetime) -> datetime:
    """取该时刻所在自然日的零点（按 UTC 处理，避免跨时区日界漂移）。"""
    combined = datetime.combine(value.astimezone(UTC).date(), time.min, tzinfo=UTC)
    return combined
