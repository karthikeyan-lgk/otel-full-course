"""OpenTelemetry metrics setup shared by the GullakPay lab services: OTLP over HTTP to the Collector every 5 s."""
from opentelemetry import metrics
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource


def setup_metrics(service: str):
    reader = PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=5000)
    provider = MeterProvider(resource=Resource.create({"service.name": service}), metric_readers=[reader])
    metrics.set_meter_provider(provider)
    return metrics.get_meter(service)
