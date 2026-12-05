"""OpenTelemetry for every service: OTLP/HTTP to the Collector (OTEL_EXPORTER_OTLP_ENDPOINT), traces + metrics."""
import os
from opentelemetry import trace, metrics
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5]  # seconds


def setup(service: str, sample: float = 1.0):
    zone = os.environ.get("ZONE", "")
    attrs = {"service.name": service, "service.instance.id": f"{service}-{zone}" if zone else service}
    if zone:
        attrs["cloud.availability_zone"] = f"lab-west2-{zone}"
    res = Resource.create(attrs)
    tp = TracerProvider(resource=res, sampler=ParentBased(TraceIdRatioBased(sample)))
    tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(), max_queue_size=20000))
    trace.set_tracer_provider(tp)
    reader = PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=5000)
    mp = MeterProvider(resource=res, metric_readers=[reader])
    metrics.set_meter_provider(mp)
    return trace.get_tracer(service), metrics.get_meter(service), tp, mp
