from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING
from urllib.parse import SplitResult, urlsplit, urlunsplit

from fastapi.telemetry import TelemetryConfig

if TYPE_CHECKING:
    from app.core.config import Settings

OTLP_ENDPOINT_ENV = "OTEL_EXPORTER_OTLP_ENDPOINT"
OTLP_HTTP_TRACES_PATH = "/v1/traces"
_VALUE_NOT_SHOWN = "The value is not shown because it may contain credentials."

# FastAPI's native telemetry would trace every request (raw query strings included)
# once an exporter installs a global provider. Request tracing stays opt-in, so the
# exporter only carries explicitly emitted spans.
NATIVE_TELEMETRY_DISABLED: TelemetryConfig = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}


def _parse_collector_url(endpoint: str) -> SplitResult | None:
    try:
        parts = urlsplit(endpoint)
        if parts.port == 0:
            return None
    except ValueError:  # an unclosed IPv6 bracket, or a non-numeric or out-of-range port
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return parts


def normalize_otlp_traces_endpoint(endpoint: str) -> str:
    """Return the OTLP/HTTP traces URL for a collector base URL or traces endpoint.

    The value must be an absolute http:// or https:// URL with a host; credentials in it
    (http://user:password@host) are allowed. Anything else could never be exported to,
    and the exporter would log it on every batch, so startup refuses it.

    Only the URL path changes: trailing slashes are dropped and /v1/traces is appended
    unless the path already ends with it. The query string is kept. OTLP paths are
    case-sensitive, so a path ending in another spelling of /v1/traces (/V1/TRACES) is
    neither the traces path nor a plausible base path; it is refused rather than doubled.

    Errors name the variable, never its value. Nothing here logs the endpoint.
    """
    parts = _parse_collector_url(endpoint.strip())
    if parts is None:
        raise RuntimeError(
            f"{OTLP_ENDPOINT_ENV} must be an absolute http:// or https:// URL with a host, "
            f"such as http://otel-collector:4318. {_VALUE_NOT_SHOWN}"
        )
    path = parts.path.rstrip("/")
    if not path.endswith(OTLP_HTTP_TRACES_PATH):
        if path.lower().endswith(OTLP_HTTP_TRACES_PATH):
            raise RuntimeError(
                f"{OTLP_ENDPOINT_ENV} must end in {OTLP_HTTP_TRACES_PATH} in lower case when it names the "
                f"traces endpoint (OTLP paths are case-sensitive). {_VALUE_NOT_SHOWN}"
            )
        path = f"{path}{OTLP_HTTP_TRACES_PATH}"
    return urlunsplit(parts._replace(path=path))


def _configure_otlp_exporter(endpoint: str, service_name: str) -> None:
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            f"OpenTelemetry export requires opentelemetry SDK/exporter dependencies when {OTLP_ENDPOINT_ENV} is set."
        ) from exc

    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)


def configure_opentelemetry(
    settings: "Settings",
    *,
    configure_exporter: Callable[[str, str], None] = _configure_otlp_exporter,
) -> bool:
    endpoint = (settings.otel_exporter_otlp_endpoint or "").strip()
    if not endpoint:
        return False
    configure_exporter(normalize_otlp_traces_endpoint(endpoint), settings.otel_service_name)
    return True
