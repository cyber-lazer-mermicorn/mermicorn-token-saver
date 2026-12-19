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
