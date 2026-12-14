from __future__ import annotations

import sys

from app.core.config import Settings
from app.main import create_app
from app.middleware.rate_limit.middleware import RATE_LIMIT_BACKEND_UNAVAILABLE_TOTAL


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "debug": True,
        "secret_key": "test-secret-key-32-chars-minimum-value",
        "app_name": "RiskHub",
        "app_version": "1.0.0-test",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_metrics_route_absent_by_default_and_present_when_enabled() -> None:
    default_app = create_app(_settings(metrics_enabled=False))
    metrics_app = create_app(_settings(metrics_enabled=True))

    assert "/metrics" not in {getattr(route, "path", "") for route in default_app.routes}
    assert "/metrics" in {getattr(route, "path", "") for route in metrics_app.routes}


def test_rate_limit_backend_unavailable_counter_is_scrapable_when_metrics_enabled() -> None:
    create_app(_settings(metrics_enabled=True))

    RATE_LIMIT_BACKEND_UNAVAILABLE_TOTAL.inc()

    samples = [
        sample
        for metric in RATE_LIMIT_BACKEND_UNAVAILABLE_TOTAL.collect()
        for sample in metric.samples
        if sample.name == "riskhub_rate_limit_backend_unavailable_total"
    ]
    assert samples
    assert samples[0].labels == {}


def test_otel_exporter_is_configured_only_when_endpoint_set(monkeypatch) -> None:
    from app.core.otel import configure_opentelemetry

    calls: list[tuple[str, str]] = []

    def fake_configure(endpoint: str, service_name: str) -> None:
        calls.append((endpoint, service_name))

    assert configure_opentelemetry(_settings(), configure_exporter=fake_configure) is False
    assert calls == []

    assert (
        configure_opentelemetry(
            _settings(
                otel_exporter_otlp_endpoint="http://otel-collector:4318/v1/traces",
                otel_service_name="riskhub-api",
            ),
            configure_exporter=fake_configure,
        )
        is True
    )
    assert calls == [("http://otel-collector:4318/v1/traces", "riskhub-api")]


def test_otel_exporter_normalizes_collector_base_url_to_traces_endpoint(monkeypatch) -> None:
    from app.core.otel import configure_opentelemetry

    calls: list[tuple[str, str]] = []

    def fake_configure(endpoint: str, service_name: str) -> None:
        calls.append((endpoint, service_name))

    assert (
        configure_opentelemetry(
            _settings(otel_exporter_otlp_endpoint="http://otel-collector:4318"),
            configure_exporter=fake_configure,
        )
        is True
    )
    assert (
        configure_opentelemetry(
            _settings(otel_exporter_otlp_endpoint="http://otel-collector:4318/"),
            configure_exporter=fake_configure,
        )
        is True
    )
    assert calls == [
        ("http://otel-collector:4318/v1/traces", "riskhub-api"),
        ("http://otel-collector:4318/v1/traces", "riskhub-api"),
    ]


def test_otel_missing_dependency_error_is_actionable(monkeypatch) -> None:
    import builtins

    from app.core.otel import configure_opentelemetry

    for name in list(sys.modules):
        if name.startswith("opentelemetry"):
            monkeypatch.delitem(sys.modules, name, raising=False)

    original_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name.startswith("opentelemetry"):
            raise ModuleNotFoundError(name)
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    try:
        configure_opentelemetry(
            _settings(otel_exporter_otlp_endpoint="http://otel-collector:4318/v1/traces"),
        )
    except RuntimeError as exc:
        assert "opentelemetry" in str(exc)
        assert "OTEL_EXPORTER_OTLP_ENDPOINT" in str(exc)
    else:
        raise AssertionError("missing OpenTelemetry dependencies should fail with an actionable error")


def test_configured_tracer_provider_receives_no_automatic_request_spans(monkeypatch) -> None:
    """Request tracing stays opt-in: an exporter alone must not start HTTP spans."""
    from fastapi.testclient import TestClient
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: provider)
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")

    app = create_app(_settings())
    response = TestClient(app).get("/?token=secret-value")

    assert response.status_code == 200
    assert exporter.get_finished_spans() == ()


def test_http_metrics_record_api_requests_but_skip_root_and_scrape_handlers() -> None:
    from fastapi.testclient import TestClient

    client = TestClient(create_app(_settings(metrics_enabled=True)))
    assert client.get("/api/v1/auth/config").status_code == 200
    assert client.get("/").status_code == 200
    client.get("/metrics")

    samples = [
        line
        for line in client.get("/metrics").text.splitlines()
        if line.startswith("http_requests_total{")
    ]
    assert any(
        'handler="/api/v1/auth/config"' in line and 'status="2xx"' in line
        for line in samples
    ), samples
    assert not any('handler="/"' in line or 'handler="/metrics"' in line for line in samples)
