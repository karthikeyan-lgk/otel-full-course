FROM python:3.12-slim
RUN pip install --no-cache-dir aiohttp==3.12.15 opentelemetry-sdk==1.38.0 opentelemetry-exporter-otlp-proto-http==1.38.0
WORKDIR /app
COPY otel_setup.py payments_api.py bank_sim.py loadgen.py ./
