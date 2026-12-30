"""OTLP 追踪接入（jaeger 4317/4318）。span 属性只放标识字段，禁止业务明文。"""

import logging

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from finrecagent.core.config import get_settings

logger = logging.getLogger(__name__)

_configured = False


def configure_tracing() -> None:
    """配置全局 tracer；未配置端点时跳过，不阻断服务启动。"""
    global _configured
    if _configured:
        return
    settings = get_settings()
    if not settings.bank_otlp_endpoint:
        logger.info("未配置 BANK_OTLP_ENDPOINT，跳过追踪导出")
        return
    provider = TracerProvider(resource=Resource.create({"service.name": "bank-recommend"}))
    exporter = OTLPSpanExporter(endpoint=f"{settings.bank_otlp_endpoint.rstrip('/')}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _configured = True


def get_tracer() -> trace.Tracer:
    """返回服务级 tracer。"""
    return trace.get_tracer("finrecagent")
