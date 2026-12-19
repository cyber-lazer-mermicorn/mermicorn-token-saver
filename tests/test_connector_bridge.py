"""Tests for the mermicorn-token-saver connector bridge.

The bridge is read-only: every call produces a receipt with a SHA-256
content digest and never stores material. Connectors degrade gracefully
when credentials are absent.
"""

from __future__ import annotations

import pytest

from mermicorn_token_saver.connector_bridge import (
    CATALOG,
    PROFILES,
    SCHEMA_VERSION,
    SECURITY_RULES,
    BridgeError,
    execute_read,
    validate_read_receipt,
)

CONNECTORS = {
    "supabase-health",
    "stripe-checkout-sessions",
    "linear-issues",
    "github-repos",
    "vercel-deployments",
    "sentry-issues",
    "neon-projects",
    "postman-collections",
}


def test_catalog_has_standard_connectors_and_profiles():
    assert CONNECTORS <= set(CATALOG.connectors)
    assert {"default", "operations", "observability"} <= set(PROFILES)


def test_catalog_security_rules_are_strict():
    assert SECURITY_RULES.credentials_in_source is False
    assert SECURITY_RULES.bridge_receipt_required is True
    assert (
        SECURITY_RULES.external_write_requires_source_bound_authorization is True
    )


def test_read_returns_valid_receipt_without_material(monkeypatch):
    from mermicorn_token_saver.connector_bridge import adapters

    monkeypatch.setattr(adapters, "_fetch", lambda *args, **kwargs: (200, {}, b"[]"))
    result = execute_read("supabase-health", input={"project_id": "test-project", "services": "db", "api_key": "synthetic"})
    receipt = result.receipt
    assert receipt["schema_version"] == SCHEMA_VERSION
    assert receipt["result_state"] in {"success", "error"}
    assert receipt["external_action_authorized"] is False
    assert len(receipt["material_sha256"]) == 64
    # The receipt never carries the raw material, only its digest.
    assert "material" not in receipt
    validate_read_receipt(receipt)


def test_unknown_connector_is_rejected():
    with pytest.raises(BridgeError):
        execute_read("not-a-real-connector")


def test_connector_degrades_without_credentials():
    result = execute_read("stripe-checkout-sessions", input={"secret_key": ""})
    assert result.degraded is True
    assert result.error is None or "credentials" in result.error.lower()


def test_degraded_receipt_is_still_valid():
    result = execute_read("linear-issues", input={})
    validate_read_receipt(result.receipt)
