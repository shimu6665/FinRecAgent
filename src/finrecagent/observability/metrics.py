"""Prometheus 指标：审计写入失败、明文泄漏、回放耗时与归档命中。"""

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

AUDIT_WRITE_FAILURE = Counter(
    "audit_write_failure_total",
    "审计写入失败次数（失败即关闭业务操作）",
)
SENSITIVE_LEAK = Counter(
    "audit_sensitive_leak_total",
    "审计写入前检出的明文敏感字段次数",
)
REPLAY_DURATION = Histogram(
    "replay_duration_seconds",
    "回放查询耗时",
    buckets=(0.01, 0.05, 0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 120.0),
)
REPLAY_ARCHIVE_LAYER = Counter(
    "replay_archive_layer_total",
    "回放结果中来自归档层的记录条数",
)


def render_metrics() -> tuple[bytes, str]:
    """输出当前指标快照与内容类型。"""
    return generate_latest(), CONTENT_TYPE_LATEST
