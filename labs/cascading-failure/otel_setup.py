"""OpenTelemetry for both services: OTLP/HTTP to the Collector (OTEL_EXPORTER_OTLP_ENDPOINT), traces + metrics."""
import os, socket
from opentelemetry import trace, metrics
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

# seconds; passed to every histogram as its bucket boundaries
BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30]


def node_name(ip=None) -> str:
    """Gateway replica number from Compose DNS (cascade-gateway-3 -> gw-3); anything else keeps its hostname."""
    try:
        ip = ip or socket.gethostbyname(socket.gethostname())
        for n in range(1, 21):
            try:
                if socket.gethostbyname(f"cascade-gateway-{n}") == ip:
                    return f"gw-{n}"
            except OSError:
                pass
    except OSError:
        pass
    return ip or socket.gethostname()


def setup(service: str, sample: float = 1.0):
    res = Resource.create({"service.name": service, "service.instance.id": node_name()})
    tp = TracerProvider(resource=res, sampler=ParentBased(TraceIdRatioBased(sample)))
    tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(), max_queue_size=20000))
    trace.set_tracer_provider(tp)
    reader = PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=5000)
    mp = MeterProvider(resource=res, metric_readers=[reader])
    metrics.set_meter_provider(mp)
    return trace.get_tracer(service), metrics.get_meter(service), tp, mp
