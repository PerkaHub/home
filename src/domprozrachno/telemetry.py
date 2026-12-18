from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import TraceIdRatioBased
from opentelemetry.trace import Tracer
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

from .config import Settings

ACTIVE_TRACER: ContextVar[Tracer | None] = ContextVar("active_tracer", default=None)


class Telemetry:
    def __init__(self, settings: Settings) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "dom_http_requests_total",
            "Количество ответов",
            ("route", "method", "group"),
            registry=self.registry,
        )
        self.duration = Histogram(
            "dom_http_duration_seconds",
            "Длительность HTTP",
            ("route", "method", "group"),
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
            registry=self.registry,
        )
        self.pool = Gauge("dom_db_pool_in_use", "Используемые соединения", registry=self.registry)
        self.queue = Gauge("dom_outbox_pending", "Ожидающие события", registry=self.registry)
        self.depth = Gauge(
            "dom_queue_depth", "Сообщения в очереди", ("queue",), registry=self.registry
        )
        self.failures = Counter(
            "dom_billing_failures_total",
            "Причина отказа",
            ("action", "reason"),
            registry=self.registry,
        )
        self.ready = Gauge("dom_ready", "Готовность приложения", registry=self.registry)
        self.billing = Counter(
            "dom_billing_operations_total",
            "Итоги операций",
            ("action", "result"),
            registry=self.registry,
        )
        self.version = Gauge(
            "dom_build_info",
            "Версия образа",
            ("version",),
            registry=self.registry,
        )
        self.version.labels(settings.app_version).set(1)
        self.provider = TracerProvider(
            sampler=TraceIdRatioBased(settings.trace_sample_rate),
            resource=Resource.create(
                {"service.name": "domprozrachno", "service.version": settings.app_version}
            ),
        )
        if settings.otlp_endpoint:
            self.provider.add_span_processor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otlp_endpoint, timeout=2))
            )
        self.tracer = self.provider.get_tracer("domprozrachno")

    def observe(self, route: str, method: str, status: int, seconds: float) -> None:
        group = f"{status // 100}xx"
        self.requests.labels(route, method, group).inc()
        self.duration.labels(route, method, group).observe(seconds)
        if route in ("/v1/payment-attempts", "/v1/charges/{charge_id}/publications"):
            action = "attempt" if route == "/v1/payment-attempts" else "publication"
            self.billing.labels(action, group).inc()
            if status >= 400:
                reason = {
                    403: "forbidden",
                    404: "missing",
                    409: "conflict",
                    422: "invalid",
                    429: "limited",
                    503: "unavailable",
                }.get(status, group)
                self.failures.labels(action, reason).inc()


@contextmanager
def child_span(name: str, **attributes: str) -> Iterator[None]:
    tracer = ACTIVE_TRACER.get()
    if tracer is None:
        yield
    else:
        with tracer.start_as_current_span(
            name, attributes=attributes, record_exception=False, set_status_on_exception=False
        ):
            yield
