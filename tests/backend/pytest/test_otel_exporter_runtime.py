"""The real OTLP/HTTP trace export path, run against an in-process collector.

test_metrics_runtime.py drives configure_opentelemetry() through an injected fake
exporter. These tests start the app the way a deployment does, with
OTEL_EXPORTER_OTLP_ENDPOINT in the environment and the default exporter wiring, and
read what reaches a local collector on the wire. An OpenTelemetry package rename or
exporter API change then fails here instead of at the first startup that sets the
endpoint. Nothing leaves 127.0.0.1.
"""

from __future__ import annotations

import base64
import gzip
import logging
import os
import threading
import traceback
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from opentelemetry.proto.common.v1.common_pb2 import KeyValue
from opentelemetry.proto.trace.v1.trace_pb2 import Span as OtlpSpan
from opentelemetry.sdk.trace import TracerProvider as SdkTracerProvider
from opentelemetry.util._once import Once

from app.core.config import Settings
from app.core.otel import configure_opentelemetry
from app.main import create_app

LOOPBACK = "127.0.0.1"
ENDPOINT_ENV = "OTEL_EXPORTER_OTLP_ENDPOINT"
OTLP_TRACES_PATH = "/v1/traces"
URL_SECRET = "s3cr3t-in-url-4b9e"
URL_USERINFO = f"otel-user:{URL_SECRET}"
SERVICE_NAME = "riskhub-otel-wire-test"
QUERY_SECRET = "query-secret-7f3a9c0e"
BEARER_SECRET = "bearer-secret-51d2b8aa"
FLUSH_TIMEOUT_MILLIS = 5_000


@dataclass(frozen=True)
class CollectorRequest:
    method: str
    path: str
    query: str
    content_type: str | None
    authorization: str | None
    body: bytes


class OtlpCollectorStub:
    """A minimal OTLP/HTTP collector: records each POST and acknowledges /v1/traces.

    It answers like a collector does: 200 with an empty protobuf
    ExportTraceServiceResponse on the traces path, 404 elsewhere, and it accepts the
    gzip and deflate encodings the exporter may use.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: list[CollectorRequest] = []
        collector = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                encoding = (self.headers.get("Content-Encoding") or "").lower()
                if encoding == "gzip":
                    body = gzip.decompress(body)
                elif encoding == "deflate":
                    body = zlib.decompress(body)
                target = urlsplit(self.path)
                collector._record(
                    CollectorRequest(
                        method=self.command,
                        path=target.path,
                        query=target.query,
                        content_type=self.headers.get("Content-Type"),
                        authorization=self.headers.get("Authorization"),
                        body=body,
                    )
                )
                if target.path != OTLP_TRACES_PATH:
                    self.send_error(404)
                    return
                payload = ExportTraceServiceResponse().SerializeToString()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-protobuf")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = ThreadingHTTPServer((LOOPBACK, 0), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="otlp-collector-stub",
            daemon=True,
        )

    @property
    def base_url(self) -> str:
        return f"http://{LOOPBACK}:{self._server.server_port}"

    @property
    def requests(self) -> list[CollectorRequest]:
        with self._lock:
            return list(self._requests)

    def _record(self, request: CollectorRequest) -> None:
        with self._lock:
            self._requests.append(request)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def _shut_down_installed_provider() -> None:
    """Stop the batch worker and exporter of an installed SDK provider (idempotent)."""
    provider = trace.get_tracer_provider()
    if isinstance(provider, SdkTracerProvider):
        provider.shutdown()


@pytest.fixture
def isolated_global_tracing(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give each test the unset global tracer provider, then restore the previous one.

    The OpenTelemetry API lets a process install one global tracer provider. Reset the
    globals the way opentelemetry-test-utils' reset_trace_globals() does; monkeypatch
    restores them after the test. OTEL_* variables from the outer environment would
    change the exporter, sampler or resource, so none survive into the test.
    """
    for name in list(os.environ):
        if name.startswith("OTEL_"):
            monkeypatch.delenv(name)
    monkeypatch.delenv("FASTAPI_OTEL_AUTO_CONFIGURE", raising=False)
    monkeypatch.setattr(trace, "_TRACER_PROVIDER_SET_ONCE", Once())
    monkeypatch.setattr(trace, "_TRACER_PROVIDER", None)
    monkeypatch.setattr(trace, "_PROXY_TRACER_PROVIDER", trace.ProxyTracerProvider())
    yield
    _shut_down_installed_provider()


@pytest.fixture
def collector(monkeypatch: pytest.MonkeyPatch, isolated_global_tracing: None) -> Iterator[OtlpCollectorStub]:
    # The exporter's requests session honours proxy variables; keep loopback direct.
    monkeypatch.setenv("NO_PROXY", LOOPBACK)
    monkeypatch.setenv("no_proxy", LOOPBACK)
    stub = OtlpCollectorStub()
    stub.start()
    try:
        yield stub
    finally:
        # Shut the provider down while the stub still answers, so a final export
        # cannot wait on a closed port.
        _shut_down_installed_provider()
        stub.stop()


def _settings_from_environment(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "debug": True,
        "secret_key": "test-secret-key-32-chars-minimum-value",
        "app_name": "RiskHub",
        "app_version": "1.0.0-test",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _installed_sdk_provider() -> SdkTracerProvider:
    provider = trace.get_tracer_provider()
    assert isinstance(provider, SdkTracerProvider), (
        f"startup with OTEL_EXPORTER_OTLP_ENDPOINT set must install an SDK TracerProvider, got {provider!r}"
    )
    return provider


def _attributes(key_values: Iterable[KeyValue]) -> dict[str, object]:
    decoded: dict[str, object] = {}
    for key_value in key_values:
        kind = key_value.value.WhichOneof("value")
        decoded[key_value.key] = getattr(key_value.value, kind) if kind else None
    return decoded


def _decode(request: CollectorRequest) -> ExportTraceServiceRequest:
    export = ExportTraceServiceRequest()
    export.ParseFromString(request.body)
    return export


def _spans(exports: list[ExportTraceServiceRequest]) -> list[OtlpSpan]:
    return [
        span
        for export in exports
        for resource_spans in export.resource_spans
        for scope_spans in resource_spans.scope_spans
        for span in scope_spans.spans
    ]


def _trace_exports(stub: OtlpCollectorStub) -> list[ExportTraceServiceRequest]:
    requests = stub.requests
    assert requests, "the collector received no export request"
    assert all(request.path == OTLP_TRACES_PATH for request in requests), [r.path for r in requests]
    return [_decode(request) for request in requests]


@pytest.mark.parametrize(
    ("endpoint_suffix", "expected_query"),
    [
        pytest.param("", "", id="collector-base-url"),
        pytest.param("/", "", id="collector-base-url-trailing-slash"),
        pytest.param(OTLP_TRACES_PATH, "", id="traces-endpoint"),
        pytest.param(OTLP_TRACES_PATH + "/", "", id="traces-endpoint-trailing-slash"),
        pytest.param("?tenant=riskhub", "tenant=riskhub", id="collector-base-url-query"),
        pytest.param("/?tenant=riskhub", "tenant=riskhub", id="collector-base-url-trailing-slash-query"),
        pytest.param(OTLP_TRACES_PATH + "?tenant=riskhub&a=1", "tenant=riskhub&a=1", id="traces-endpoint-query"),
        pytest.param(OTLP_TRACES_PATH + "/?tenant=riskhub", "tenant=riskhub", id="traces-endpoint-slash-query"),
    ],
)
def test_startup_with_endpoint_exports_spans_as_otlp_protobuf(
    collector: OtlpCollectorStub, monkeypatch: pytest.MonkeyPatch, endpoint_suffix: str, expected_query: str
) -> None:
    """Only the path is normalized to /v1/traces; a query string reaches the collector intact."""
    monkeypatch.setenv(ENDPOINT_ENV, collector.base_url + endpoint_suffix)

    create_app(_settings_from_environment(otel_service_name=SERVICE_NAME))

    provider = _installed_sdk_provider()
    resource = dict(provider.resource.attributes)
    assert resource["service.name"] == SERVICE_NAME
    assert resource["telemetry.sdk.name"] == "opentelemetry"
    assert resource["telemetry.sdk.language"] == "python"

    tracer = trace.get_tracer("riskhub.tests.otel_wire")
    with tracer.start_as_current_span("otel-wire-probe", attributes={"riskhub.probe": "wire"}):
        pass
    assert provider.force_flush(timeout_millis=FLUSH_TIMEOUT_MILLIS)

    [request] = collector.requests
    assert request.method == "POST"
    assert request.path == OTLP_TRACES_PATH
    assert request.query == expected_query
    assert request.content_type == "application/x-protobuf"
    export = _decode(request)
    [resource_spans] = export.resource_spans
    exported_resource = _attributes(resource_spans.resource.attributes)
    assert exported_resource["service.name"] == SERVICE_NAME
    assert exported_resource["telemetry.sdk.language"] == "python"
    [span] = _spans([export])
    assert span.name == "otel-wire-probe"
    assert _attributes(span.attributes) == {"riskhub.probe": "wire"}


@pytest.mark.parametrize(
    "endpoint",
    [None, "", "   "],
    ids=["unset", "empty-as-in-env-templates", "blank"],
)
def test_startup_without_endpoint_installs_no_tracer_provider(
    isolated_global_tracing: None, monkeypatch: pytest.MonkeyPatch, endpoint: str | None
) -> None:
    if endpoint is not None:
        monkeypatch.setenv(ENDPOINT_ENV, endpoint)

    create_app(_settings_from_environment())

    provider = trace.get_tracer_provider()
    assert isinstance(provider, trace.ProxyTracerProvider), provider
    span = trace.get_tracer("riskhub.tests.otel_wire").start_span("no-exporter-probe")
    try:
        assert not span.is_recording()
    finally:
        span.end()


def _assert_refused_without_echo(
    excinfo: pytest.ExceptionInfo[RuntimeError],
    endpoint: str,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> str:
    """The startup error names the variable but never repeats its value, which may hold credentials.

    It also chains nothing: a parser error such as urlsplit's ValueError can quote part
    of the value, so a `raise ... from err` would carry it into the traceback.
    """
    message = str(excinfo.value)
    assert ENDPOINT_ENV in message
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None
    reported = "".join(traceback.format_exception(excinfo.value))
    captured = capsys.readouterr()
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for output in (reported, captured.out, captured.err, logged):
        assert endpoint not in output
        assert URL_SECRET not in output
    assert isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider)
    return message


@pytest.mark.parametrize(
    "path",
    ["/V1/TRACES", "/v1/Traces/", "/V1/traces?tenant=riskhub"],
    ids=["upper", "mixed-trailing-slash", "upper-with-query"],
)
def test_startup_refuses_a_case_variant_of_the_traces_path(
    isolated_global_tracing: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    path: str,
) -> None:
    """OTLP paths are case-sensitive: /V1/TRACES is not the traces path, and appending

    /v1/traces to it would post to a path no collector serves. Startup refuses it.
    """
    caplog.set_level(logging.DEBUG)
    endpoint = f"http://{URL_USERINFO}@{LOOPBACK}:4318{path}"
    monkeypatch.setenv(ENDPOINT_ENV, endpoint)

    with pytest.raises(RuntimeError) as excinfo:
        create_app(_settings_from_environment())

    message = _assert_refused_without_echo(excinfo, endpoint, capsys, caplog)
    assert "case-sensitive" in message


@pytest.mark.parametrize(
    "endpoint",
    [
        pytest.param(f"{URL_USERINFO}@{LOOPBACK}:1", id="no-scheme-with-userinfo"),
        pytest.param(f"{LOOPBACK}:4318", id="no-scheme-ip"),
        pytest.param("collector.internal:4318", id="no-scheme-host-parsed-as-scheme"),
        pytest.param(f"ftp://{URL_USERINFO}@{LOOPBACK}:4318", id="unsupported-scheme"),
        pytest.param("http:///v1/traces", id="no-host"),
        pytest.param(f"http://{URL_USERINFO}@:4318/v1/traces", id="userinfo-without-host"),
        pytest.param(f"http://{URL_USERINFO}@{LOOPBACK}:port", id="non-numeric-port"),
        pytest.param(f"http://{URL_USERINFO}@{LOOPBACK}:0", id="port-zero"),
        pytest.param(f"https://{URL_USERINFO}@[::1", id="unclosed-ipv6-host"),
        pytest.param(f"https://{URL_USERINFO}@[not-an-address]:4318", id="bracketed-non-ipv6-host"),
        pytest.param(f"http://{URL_USERINFO}@::1:4318", id="unbracketed-ipv6-host"),
        pytest.param(f"http://{URL_USERINFO}@ho st:4318", id="host-with-space"),
        pytest.param(f"http://{URL_USERINFO}@ho\tst:4318", id="host-with-tab"),
        pytest.param(f"http://{URL_USERINFO}@coll!ector:4318", id="host-with-invalid-character"),
        pytest.param(f"http://{URL_USERINFO}@{LOOPBACK}:65536", id="port-above-65535"),
        pytest.param(f"http://{URL_USERINFO}@{LOOPBACK}:-1", id="negative-port"),
    ],
)
def test_startup_refuses_a_malformed_endpoint_without_echoing_it(
    isolated_global_tracing: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    endpoint: str,
) -> None:
    """A value the exporter can never reach fails at startup, not in an export log line.

    The exporter would otherwise log the unusable URL, credentials included, at ERROR
    on every batch.
    """
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv(ENDPOINT_ENV, endpoint)

    with pytest.raises(RuntimeError) as excinfo:
        create_app(_settings_from_environment())

    message = _assert_refused_without_echo(excinfo, endpoint, capsys, caplog)
    assert "http:// or https://" in message


@pytest.mark.parametrize(
    ("password_in_url", "expected_password"),
    [
        pytest.param(URL_SECRET, URL_SECRET, id="plain"),
        pytest.param(f"{URL_SECRET}[x", f"{URL_SECRET}[x", id="raw-open-bracket"),
        pytest.param(f"x]{URL_SECRET}", f"x]{URL_SECRET}", id="raw-close-bracket"),
        pytest.param(f"{URL_SECRET}[x]y", f"{URL_SECRET}[x]y", id="raw-bracket-pair"),
        pytest.param(f"{URL_SECRET}%5Bx", f"{URL_SECRET}[x", id="percent-encoded-bracket"),
    ],
)
def test_endpoint_with_userinfo_sends_basic_auth_and_is_never_logged(
    collector: OtlpCollectorStub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    password_in_url: str,
    expected_password: str,
) -> None:
    """Credentials in a well-formed URL stay usable: they reach the collector as Basic auth only.

    Only the host and port after the last @ are validated, so a password with raw [ or ]
    (which urlsplit would refuse as a broken IPv6 literal) is passed on as written.
    """
    caplog.set_level(logging.DEBUG)
    authenticated_url = collector.base_url.replace("http://", f"http://otel-user:{password_in_url}@", 1)
    monkeypatch.setenv(ENDPOINT_ENV, authenticated_url)

    create_app(_settings_from_environment(otel_service_name=SERVICE_NAME))
    provider = _installed_sdk_provider()
    with trace.get_tracer("riskhub.tests.otel_wire").start_as_current_span("userinfo-probe"):
        pass
    assert provider.force_flush(timeout_millis=FLUSH_TIMEOUT_MILLIS)

    [request] = collector.requests
    assert request.path == OTLP_TRACES_PATH
    assert request.authorization == "Basic " + base64.b64encode(f"otel-user:{expected_password}".encode()).decode()
    assert [span.name for span in _spans([_decode(request)])] == ["userinfo-probe"]
    captured = capsys.readouterr()
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for output in (captured.out, captured.err, logged):
        assert URL_SECRET not in output


@pytest.mark.parametrize(
    ("endpoint", "expected"),
    [
        pytest.param("http://[::1]:4318", "http://[::1]:4318/v1/traces", id="ipv6-literal"),
        pytest.param("https://[2001:db8::1]/v1/traces/", "https://[2001:db8::1]/v1/traces", id="ipv6-no-port"),
        pytest.param(
            "http://[fe80::1%25eth0]:4318?tenant=a", "http://[fe80::1%25eth0]:4318/v1/traces?tenant=a", id="ipv6-zone"
        ),
        pytest.param("http://otel_collector:4318", "http://otel_collector:4318/v1/traces", id="underscore-host"),
        pytest.param("HTTPS://Collector.Example:65535", "HTTPS://Collector.Example:65535/v1/traces", id="upper-scheme"),
        pytest.param(
            f"http://u:{URL_SECRET}[x]%5B@collector:1/",
            f"http://u:{URL_SECRET}[x]%5B@collector:1/v1/traces",
            id="userinfo-kept-verbatim",
        ),
        pytest.param("http://u:p@ss@collector:4318", "http://u:p@ss@collector:4318/v1/traces", id="at-in-password"),
    ],
)
def test_accepted_endpoint_forms_reach_the_exporter_with_only_the_path_normalized(
    isolated_global_tracing: None, monkeypatch: pytest.MonkeyPatch, endpoint: str, expected: str
) -> None:
    configured: list[str] = []
    monkeypatch.setenv(ENDPOINT_ENV, endpoint)

    assert configure_opentelemetry(
        _settings_from_environment(), configure_exporter=lambda url, _service: configured.append(url)
    )

    assert configured == [expected]


def test_request_query_strings_and_tokens_never_reach_the_collector(
    collector: OtlpCollectorStub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FastAPI's native request tracing records raw query strings; it stays off (#224)."""
    monkeypatch.setenv(ENDPOINT_ENV, collector.base_url)
    client = TestClient(create_app(_settings_from_environment(otel_service_name=SERVICE_NAME)))
    provider = _installed_sdk_provider()

    headers = {"Authorization": f"Bearer {BEARER_SECRET}"}
    responses = [
        client.get(f"/?token={QUERY_SECRET}", headers=headers),
        client.get(f"/api/v1/auth/config?access_token={QUERY_SECRET}&code={QUERY_SECRET}", headers=headers),
        client.get(f"/api/v1/otel-wire-missing-route?token={QUERY_SECRET}", headers=headers),
    ]
    assert [response.status_code for response in responses] == [200, 200, 404]

    # A span emitted after the requests proves the pipeline delivers, so a clean
    # result cannot come from an exporter that never sends.
    with trace.get_tracer("riskhub.tests.otel_wire").start_as_current_span("after-requests-probe"):
        pass
    assert provider.force_flush(timeout_millis=FLUSH_TIMEOUT_MILLIS)

    exports = _trace_exports(collector)
    spans = _spans(exports)
    exported = [(span.name, _attributes(span.attributes)) for span in spans]
    for request in collector.requests:
        assert QUERY_SECRET.encode() not in request.body, exported
        assert BEARER_SECRET.encode() not in request.body, exported
    assert [name for name, _ in exported] == ["after-requests-probe"], (
        "request tracing is opt-in (docs/deployment/README.md); no request span may be exported",
        exported,
    )


def test_lifespan_teardown_flushes_installed_tracer_provider(
    collector: OtlpCollectorStub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.otel import shutdown_opentelemetry

    monkeypatch.setenv(ENDPOINT_ENV, collector.base_url)
    create_app(_settings_from_environment(otel_service_name=SERVICE_NAME))
    with trace.get_tracer("riskhub.tests.otel_wire").start_as_current_span("shutdown-flush-probe"):
        pass

    shutdown_opentelemetry()

    exports = _trace_exports(collector)
    assert [span.name for span in _spans(exports)] == ["shutdown-flush-probe"]
