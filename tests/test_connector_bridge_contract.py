"""Offline provider contract regressions; no production credentials or calls."""
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from mermicorn_token_saver.connector_bridge import (
    ReceiptError, execute_read, validate_read_receipt,
)
from mermicorn_token_saver.connector_bridge import adapters, dispatch


def test_health_uses_documented_path_query_and_auth(monkeypatch):
    calls = []

    def fetch(url, **kwargs):
        calls.append((url, kwargs))
        return 200, {}, json.dumps([{"name": "db", "healthy": True}]).encode()

    monkeypatch.setattr(adapters, "_fetch", fetch)
    result = execute_read("supabase-health", input={
        "project_id": "abcdefghijklmnopqrst", "services": ["db", "auth"],
        "api_key": "synthetic-auth",
    })
    assert result.result_state == "success"
    assert len(calls) == 1
    url, kwargs = calls[0]
    parsed = urlsplit(url)
    assert parsed.path == "/v1/projects/abcdefghijklmnopqrst/health"
    assert parse_qs(parsed.query) == {"services": ["db", "auth"]}
    assert kwargs["headers"]["Authorization"] == "Bearer synthetic-auth"
    assert "synthetic-auth" not in url


def test_missing_health_credentials_do_not_call_provider(monkeypatch):
    calls = []
    def fetch(*args, **kwargs):
        calls.append(1)
        return 401, {}, b"{}"
    monkeypatch.setattr(adapters, "_fetch", fetch)
    result = execute_read("supabase-health", input={"project_id": "test-project", "services": "db"})
    assert calls == []
    assert result.degraded
    validate_read_receipt(result.receipt)


def test_receipt_excludes_credential_inputs(monkeypatch):
    monkeypatch.setattr(dispatch, "read_connector",
                        lambda *args: {"status": "ok", "repos": []})
    a = execute_read("github-repos", input={"token": "synthetic-one", "page": 1})
    b = execute_read("github-repos", input={"token": "synthetic-two", "page": 1})
    c = execute_read("github-repos", input={"token": "synthetic-two", "page": 2})
    assert a.receipt["material_sha256"] == b.receipt["material_sha256"]
    assert a.receipt["material_sha256"] != c.receipt["material_sha256"]


def test_receipt_rejects_invalid_digest():
    result = execute_read("stripe-checkout-sessions", input={})
    for invalid in ("not-a-digest", "z" * 64):
        with pytest.raises(ReceiptError):
            validate_read_receipt({**result.receipt, "material_sha256": invalid})


def test_health_rejects_missing_path_or_services_without_request(monkeypatch):
    calls = []
    def fetch(*args, **kwargs):
        calls.append(1)
        return 200, {}, b"[]"
    monkeypatch.setattr(adapters, "_fetch", fetch)
    for fields in ({"services": "db"}, {"project_id": "test-project"}):
        result = execute_read("supabase-health", input={"api_key": "synthetic-auth", **fields})
        assert result.result_state == "error"
    assert calls == []

def test_redirect_never_forwards_credentials():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append((self.path, self.headers.get("Authorization")))
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Location", "/destination")
            else:
                self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(adapters.AdapterError, match="redirect refused"):
            adapters._fetch(f"http://127.0.0.1:{server.server_port}/start",
                            headers={"Authorization": "Bearer synthetic"})
        assert received == [("/start", "Bearer synthetic")]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_error_receipt_does_not_echo_exception_secret(monkeypatch):
    def fail(*args):
        raise RuntimeError("synthetic-secret")
    monkeypatch.setattr(dispatch, "read_connector", fail)
    result = execute_read("github-repos", input={"token": "synthetic-secret"})
    assert result.result_state == "error"
    assert "synthetic-secret" not in repr(result)
    validate_read_receipt(result.receipt)

def test_linear_uses_personal_key_scalar_priority_and_cursor(monkeypatch):
    requests = []
    def fetch(url, **kwargs):
        requests.append((url, kwargs))
        return 200, {}, json.dumps({"data": {"issues": {
            "nodes": [{"id": "1", "priority": 2}],
            "pageInfo": {"hasNextPage": True, "endCursor": "next"},
        }}}).encode()
    monkeypatch.setattr(adapters, "_fetch", fetch)
    result = execute_read("linear-issues", input={"api_key": "synthetic", "first": 3, "after": "cursor"})
    assert result.result_state == "success"
    url, kw = requests[0]
    assert url == "https://api.linear.app/graphql"
    assert kw["method"] == "POST"
    assert kw["headers"]["Authorization"] == "synthetic"
    body = json.loads(kw["data"])
    assert body["variables"] == {"first": 3, "after": "cursor"}
    assert "priority {" not in body["query"]
    assert result.data["page_info"]["endCursor"] == "next"


@pytest.mark.parametrize("payload", [
    {"errors": [{"message": "synthetic-secret"}]},
    {"data": None},
    {"data": {"issues": {"nodes": []}}},
])
def test_linear_http_200_with_invalid_graphql_data_fails_closed(monkeypatch, payload):
    monkeypatch.setattr(adapters, "_fetch", lambda *a, **k: (200, {}, json.dumps(payload).encode()))
    result = execute_read("linear-issues", input={"api_key": "synthetic"})
    assert result.result_state == "error"
    assert result.degraded
    assert "synthetic-secret" not in repr(result)
    validate_read_receipt(result.receipt)


def test_transport_failure_is_a_distinct_safe_error(monkeypatch):
    import urllib.error
    class Opener:
        def open(self, *args, **kwargs):
            raise urllib.error.URLError("synthetic-secret")
    monkeypatch.setattr(adapters.urllib.request, "build_opener", lambda *a: Opener())
    result = execute_read("github-repos", input={"token": "synthetic-secret"})
    assert result.result_state == "error"
    assert "AdapterTransportError" in result.error
    assert "synthetic-secret" not in repr(result)


def test_catalog_import_is_lazy_and_invalid_files_fail_closed(tmp_path):
    import subprocess
    import sys
    from mermicorn_token_saver.connector_bridge import CatalogError, load_catalog
    script = """
from pathlib import Path
def blocked(*args, **kwargs):
    raise AssertionError('catalog read during import')
Path.read_text = blocked
import mermicorn_token_saver.connector_bridge as bridge
assert callable(bridge.execute_read)
"""
    subprocess.run([sys.executable, "-c", script], check=True)
    with pytest.raises(CatalogError):
        load_catalog(tmp_path / "missing.json")
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{")
    with pytest.raises(CatalogError):
        load_catalog(invalid)


def test_unicode_digest_format_is_explicit_and_order_independent():
    from mermicorn_token_saver.connector_bridge import canonical_json, material_sha256
    a = {"z": "雪", "a": "é"}
    b = {"a": "é", "z": "雪"}
    assert canonical_json(a) == '{"a":"é","z":"雪"}'
    assert material_sha256(a) == material_sha256(b)

@pytest.mark.parametrize("connector,fields,expected_header,expected_value", [
    ("supabase-health", {"api_key": "synthetic"}, "Authorization", "Bearer synthetic"),
    ("stripe-checkout-sessions", {"secret_key": "synthetic"}, "Authorization", "Bearer synthetic"),
    ("linear-issues", {"api_key": "synthetic"}, "Authorization", "synthetic"),
    ("github-repos", {"token": "synthetic"}, "Authorization", "token synthetic"),
    ("vercel-deployments", {"token": "synthetic"}, "Authorization", "Bearer synthetic"),
    ("sentry-issues", {"token": "synthetic"}, "Authorization", "Bearer synthetic"),
    ("neon-projects", {"api_key": "synthetic"}, "Authorization", "Bearer synthetic"),
    ("postman-collections", {"api_key": "synthetic"}, "X-API-Key", "synthetic"),
])
def test_shared_auth_preserves_existing_header_contracts(connector, fields, expected_header, expected_value):
    from mermicorn_token_saver.connector_bridge import CATALOG
    headers = adapters._auth_headers(CATALOG.connectors[connector], fields)
    assert headers[expected_header] == expected_value
    assert expected_header not in adapters._auth_headers(CATALOG.connectors[connector], {})

def test_sentry_uses_org_scoped_read_api_not_dsn(monkeypatch):
    calls = []
    def fetch(url, **kwargs):
        calls.append((url, kwargs))
        return 200, {}, b"[]"
    monkeypatch.setattr(adapters, "_fetch", fetch)
    assert execute_read("sentry-issues", input={"dsn": "synthetic"}).degraded
    assert calls == []
    result = execute_read("sentry-issues", input={
        "token": "synthetic", "organization_id_or_slug": "test-org", "project": [1, 2],
    })
    assert result.result_state == "success"
    url, kw = calls[0]
    assert urlsplit(url).path == "/api/0/organizations/test-org/issues/"
    assert parse_qs(urlsplit(url).query) == {"project": ["1", "2"]}
    assert kw["headers"]["Authorization"] == "Bearer synthetic"
    assert "synthetic" not in url


def test_postman_uses_key_header_and_never_query_credentials(monkeypatch):
    calls = []
    def fetch(url, **kwargs):
        calls.append((url, kwargs))
        return 200, {}, b'{"collections":[]}'
    monkeypatch.setattr(adapters, "_fetch", fetch)
    result = execute_read("postman-collections", input={"api_key": "synthetic", "limit": 3})
    assert result.result_state == "success"
    url, kw = calls[0]
    assert url == "https://api.postman.com/collections?limit=3"
    assert kw["headers"]["X-API-Key"] == "synthetic"
    assert "Authorization" not in kw["headers"]
