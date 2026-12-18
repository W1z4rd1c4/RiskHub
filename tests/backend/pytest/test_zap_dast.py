from __future__ import annotations

import json
import secrets
from http.client import HTTPMessage
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
ORIGIN = "https://127.0.0.1:18443"


@pytest.fixture
def dast(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from security import run_zap_dast

    return run_zap_dast


def test_zap_runs_in_security_workflow_and_uploads_only_the_summary(dast):
    workflow = yaml.safe_load((ROOT / ".github/workflows/security.yml").read_text())
    job = workflow["jobs"]["zap-dast"]
    assert job["permissions"] == {"contents": "read"}
    assert "if" not in job and not job.get("continue-on-error")
    (scan,) = [step for step in job["steps"] if "run_zap_dast.py" in step.get("run", "")]
    assert "if" not in scan and not scan.get("continue-on-error")
    uploads = [step for step in job["steps"] if step.get("uses", "").startswith("actions/upload-artifact@")]
    assert len(uploads) == 1
    assert uploads[0]["if"] == "always()"
    assert uploads[0]["with"]["path"] == dast.OUTPUT.relative_to(ROOT).as_posix()
    assert uploads[0]["with"]["if-no-files-found"] == "error"


@pytest.mark.parametrize("filename", ["frontend/nginx.conf", "scripts/deploy/templates/linux/nginx-site.conf.tmpl"])
def test_discovery_uses_the_installed_authority_without_browser_credentials(filename):
    config = (ROOT / filename).read_text(encoding="utf-8")
    discovery = config.split("oauth-authorization-server|oauth-protected-resource", 1)[1].split(
        "location ^~ /api/", 1
    )[0]
    assert "limit_except GET { deny all; }" in discovery
    assert "proxy_pass_request_headers off;" in discovery
    fields = [line.strip() for line in discovery.splitlines() if "proxy_set_header " in line]
    assert fields == ["proxy_set_header Host $server_name;", "proxy_set_header X-Forwarded-Proto $scheme;"]
    assert "location = /mcp { return 404; }" in config


def test_zap_plan_is_passive_and_matches_the_response_checks(dast):
    plan = yaml.safe_load((dast.FIXTURES / "plan.yaml").read_text())
    assert plan["env"]["parameters"]["failOnWarning"] is True
    assert plan["env"]["parameters"]["failOnError"] is True
    config, requests, wait, report = plan["jobs"]
    assert config == {"type": "passiveScan-config", "parameters": {"scanOnlyInScope": True}}
    assert requests["type"] == "requestor"
    assert requests["requests"] == [
        {"url": "https://127.0.0.1:${RISKHUB_DAST_PORT}" + path, "method": "GET", "responseCode": status}
        for path, status in dast.ROUTES.items()
    ]
    assert len(dast.ROUTES) == 15
    assert dast.ROUTES["/api/v1/admin/ai-integration"] == dast.ROUTES["/api/v1/auth/connections"] == 401
    assert dast.ROUTES["/api/oauth/authorize"] == 400
    assert dast.ROUTES["/api/oauth/token"] == 405
    assert dast.ROUTES["/.well-known/oauth-protected-resource/mcp"] == dast.ROUTES["/mcp"] == 404
    assert wait["type"] == "passiveScan-wait"
    assert report["type"] == "report"
    assert report["parameters"]["template"] == "traditional-json"
    assert "risks" not in report["parameters"]


@pytest.mark.parametrize(
    "path", ["/api/oauth/authorize", "/.well-known/oauth-protected-resource", "/api/v1/admin/ai-integration"]
)
def test_unapproved_integration_responses_are_inert(dast, path):
    headers = HTTPMessage()
    for name, value in dast.EXPECTED_HEADERS.items():
        headers[name] = "no-referrer" if name == "referrer-policy" else value
    headers.replace_header("Content-Security-Policy", dast.API_CSP)
    headers["Cross-Origin-Resource-Policy"] = "same-origin"
    headers["Cache-Control"] = "no-store"
    assert not dast.check_headers(path, headers)
    for name, value in (("Set-Cookie", "invalid"), ("Location", "/"), ("Referrer-Policy", "no-referrer")):
        fields = HTTPMessage()
        for key, existing in headers.items():
            fields[key] = existing
        fields[name] = value
        assert dast.check_headers(path, fields)


def test_auth_headers_cannot_be_duplicated_or_weakened(dast):
    token = secrets.token_urlsafe(32)
    headers = HTTPMessage()
    for name, value in dast.EXPECTED_HEADERS.items():
        headers[name] = "no-referrer" if name == "referrer-policy" else value
    headers.replace_header("Content-Security-Policy", dast.API_CSP)
    headers["Cross-Origin-Resource-Policy"] = "same-origin"
    headers["Cache-Control"] = "no-store"
    headers["X-CSRF-Token"] = token
    cookie = f"riskhub_csrf_token={token}; Path=/; Secure; SameSite=Lax"
    headers["Set-Cookie"] = f"{cookie}; HttpOnly"
    assert dast.check_headers(dast.CSRF_PATH, headers) == []

    for key in (*dast.EXPECTED_HEADERS, "cache-control", "x-csrf-token", "set-cookie"):
        original = headers[key]
        headers[key.upper()] = original
        assert dast.check_headers(dast.CSRF_PATH, headers), key
        del headers[key]
        headers[key] = original

    for key, invalid in (
        ("Content-Security-Policy", "img-src 'self' https:"),
        ("Content-Security-Policy", "img-src *"),
        ("Content-Security-Policy", dast.EXPECTED_HEADERS["content-security-policy"]),
        ("Referrer-Policy", "strict-origin-when-cross-origin"),
        ("X-CSRF-Token", secrets.token_urlsafe(32)),
        ("Set-Cookie", cookie),
        ("Set-Cookie", cookie.replace("Secure", "HttpOnly")),
    ):
        original = headers[key]
        headers.replace_header(key, invalid)
        errors = dast.check_headers(dast.CSRF_PATH, headers)
        assert errors and token not in str(errors)
        headers.replace_header(key, original)
    headers["Server"] = "nginx/1.2.3"
    assert dast.check_headers(dast.CSRF_PATH, headers)


@pytest.fixture
def evidence(dast):
    responses = {path: {"status": code, "errors": []} for path, code in dast.ROUTES.items()}
    report = {
        "@version": "2.17.1",
        "site": [{"@name": ORIGIN, "alerts": []}],
        "insights": [{"key": "insight.endpoint.total", "site": ORIGIN, "statistic": str(len(dast.ROUTES))}],
    }
    return report, responses


@pytest.mark.parametrize(("risk", "result"), [("0", "PASS"), ("1", "PASS"), ("2", "FAIL"), ("3", "FAIL")])
def test_zap_counts_types_and_discards_sensitive_fields(dast, evidence, risk, result):
    report, responses = evidence
    sensitive = secrets.token_urlsafe(32)
    report["site"][0]["alerts"].append(
        {
            "alertRef": "10055-4",
            "riskcode": risk,
            "count": "2",
            "instances": [{"uri": ORIGIN + path, "evidence": sensitive} for path in ("/", "/login")],
        }
    )
    summary = dast.summarize(report, ORIGIN, responses)
    assert summary["result"] == result
    assert summary["counts"][dast.LEVELS[int(risk)]] == 1
    assert summary["alerts"][0]["paths"] == ["/", "/login"]
    assert sensitive not in json.dumps(summary)


def test_zap_rejects_empty_partial_or_wrong_site_reports(dast, evidence):
    report, responses = evidence
    assert dast.summarize(report, ORIGIN, responses)["result"] == "PASS"
    with pytest.raises(ValueError):
        dast.summarize(report, "https://other.invalid", responses)
    report["insights"][0]["statistic"] = str(len(dast.ROUTES) - 1)
    with pytest.raises(ValueError):
        dast.summarize(report, ORIGIN, responses)
    report["site"] = []
    with pytest.raises(ValueError):
        dast.summarize(report, ORIGIN, responses)


def test_zap_fails_on_unexpected_status_even_without_alerts(dast, evidence):
    report, responses = evidence
    responses["/api/v1/auth/me"]["status"] = 200
    assert dast.summarize(report, ORIGIN, responses)["result"] == "FAIL"


def test_nginx_header_fallbacks_match_on_linux_and_docker():
    snippet = (ROOT / "frontend/nginx/security-headers.conf").read_text()
    linux = (ROOT / "scripts/deploy/templates/linux/nginx-site.conf.tmpl").read_text()
    docker = (ROOT / "frontend/nginx.conf").read_text()
    assert "server_tokens off;" in docker
    assert linux.count("server_tokens off;") == linux.count("server {") == 2

    # Linux also upgrades insecure requests. The Docker demo serves plain HTTP.
    def directives(text):
        return [
            line.strip().replace(" upgrade-insecure-requests;", "")
            for line in text.splitlines()
            if line.strip().startswith(("map ", '"" ', "add_header ", '"~^:'))
        ]

    assert "upgrade-insecure-requests;" in linux and "upgrade-insecure-requests;" not in snippet
    assert directives(linux) == directives(snippet)


def test_zap_scanner_failure_never_uses_an_old_report(tmp_path, monkeypatch, dast, evidence):
    _, responses = evidence
    monkeypatch.setattr(dast, "check_responses", lambda *_: responses)
    monkeypatch.setattr(dast.process, "run", lambda *args, **kwargs: dast.process.CompletedProcess(args, 2))
    (tmp_path / "raw.json").write_text("stale")
    result = dast.scan(tmp_path, 18443)
    assert result["result"] == "FAIL" and result["scanner_exit"] == 2
    assert result["responses"] == responses
