"""Read-only connectors for the connector bridge.

Each adapter performs a read-only fetch against a third-party service
using only the Python standard library (``urllib`` / ``http``).

Adapters degrade gracefully without credentials: when a connector
requires credentials that are absent, the adapter returns a degraded
payload rather than raising. No secrets are ever stored or logged.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .catalog import ConnectorEntry

DEFAULT_TIMEOUT = 10


class AdapterError(Exception):
    """Raised when an adapter cannot complete a read."""


def _fetch(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[int, dict[str, str], bytes]:
    """Perform an HTTP request using stdlib urllib.

    Returns ``(status, headers, body)``.
    """
    req = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, dict(resp.headers), body
    except urllib.error.HTTPError as exc:
        body = exc.read() or b""
        return exc.code, dict(exc.headers), body


def _json_body(body: bytes) -> Any:
    try:
        return json.loads(body.decode("utf-8")) if body else None
    except (ValueError, UnicodeDecodeError) as exc:
        raise AdapterError(f"invalid JSON body: {exc}") from exc


def _build_url(entry: ConnectorEntry, input: dict[str, Any]) -> str:
    """Build the request URL from the catalog endpoint and input params."""
    endpoint = entry.endpoint
    params = {k: v for k, v in input.items() if k not in _CREDENTIAL_KEYS}
    if params:
        separator = "&" if "?" in endpoint else "?"
        endpoint = f"{endpoint}{separator}{urllib.parse.urlencode(params)}"
    return endpoint


def _auth_headers(entry: ConnectorEntry, input: dict[str, Any]) -> dict[str, str]:
    """Build authorization headers without embedding credentials in source."""
    headers: dict[str, str] = {"Accept": "application/json"}
    cred_key = _CREDENTIAL_KEYS.get(entry.auth)
    if cred_key and cred_key in input:
        token = str(input[cred_key])
        if entry.auth == "api_key" or entry.auth == "secret_key":
            headers["Authorization"] = f"Bearer {token}"
        elif entry.auth == "token":
            headers["Authorization"] = f"token {token}"
        elif entry.auth == "dsn":
            headers["X-Sentry-Auth"] = f"Sentry sentry_key={token}"
    return headers


_CREDENTIAL_KEYS = {
    "api_key": "api_key",
    "secret_key": "secret_key",
    "token": "token",
    "dsn": "dsn",
}


# ── Per-connector adapters ──────────────────────────────────────────────


def _supabase_health(entry: ConnectorEntry, input: dict[str, Any]) -> dict[str, Any]:
    url = _build_url(entry, input)
    status, _headers, body = _fetch(url)
    if status >= 400:
        raise AdapterError(f"supabase health returned HTTP {status}")
    payload = _json_body(body)
    project_id = input.get("project_id", "unknown")
    return {
        "connector": "supabase-health",
        "project_id": project_id,
        "status": "ok" if status == 200 else "degraded",
        "payload": payload,
    }


def _stripe_checkout_sessions(
    entry: ConnectorEntry, input: dict[str, Any]
) -> dict[str, Any]:
    secret_key = input.get("secret_key")
    if not secret_key:
        return {
            "connector": "stripe-checkout-sessions",
            "status": "degraded",
            "reason": "missing credentials",
            "sessions": [],
        }
    url = _build_url(entry, input)
    status, _headers, body = _fetch(
        url, headers={"Authorization": f"Bearer {secret_key}"}
    )
    if status >= 400:
        raise AdapterError(f"stripe checkout sessions returned HTTP {status}")
    payload = _json_body(body) or {}
    sessions = payload.get("data", []) if isinstance(payload, dict) else []
    return {
        "connector": "stripe-checkout-sessions",
        "status": "ok",
        "sessions": sessions,
    }


def _linear_issues(entry: ConnectorEntry, input: dict[str, Any]) -> dict[str, Any]:
    api_key = input.get("api_key")
    if not api_key:
        return {
            "connector": "linear-issues",
            "status": "degraded",
            "reason": "missing credentials",
            "issues": [],
        }
    url = entry.endpoint
    query = "{ issues(first: 5) { nodes { id identifier title priority { level } } } }"
    body = json.dumps({"query": query}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=DEFAULT_TIMEOUT) as resp:
            payload = _json_body(resp.read())
    except urllib.error.HTTPError as exc:
        raise AdapterError(f"linear issues returned HTTP {exc.code}") from exc
    issues = (
        (payload or {}).get("data", {}).get("issues", {}).get("nodes", [])
        if isinstance(payload, dict)
        else []
    )
    return {
        "connector": "linear-issues",
        "status": "ok",
        "issues": issues,
    }


def _github_repos(entry: ConnectorEntry, input: dict[str, Any]) -> dict[str, Any]:
    url = _build_url(entry, input)
    headers = {"Accept": "application/vnd.github+json"}
    token = input.get("token")
    if token:
        headers["Authorization"] = f"token {token}"
    status, _headers, body = _fetch(url, headers=headers)
    if status >= 400:
        raise AdapterError(f"github repos returned HTTP {status}")
    payload = _json_body(body) or []
    repos = []
    for item in payload if isinstance(payload, list) else []:
        repos.append(
            {
                "id": item.get("id"),
                "full_name": item.get("full_name"),
                "description": item.get("description"),
                "private": item.get("private"),
                "default_branch": item.get("default_branch"),
            }
        )
    return {
        "connector": "github-repos",
        "status": "ok",
        "repos": repos,
    }


def _vercel_deployments(entry: ConnectorEntry, input: dict[str, Any]) -> dict[str, Any]:
    token = input.get("token")
    if not token:
        return {
            "connector": "vercel-deployments",
            "status": "degraded",
            "reason": "missing credentials",
            "deployments": [],
        }
    url = _build_url(entry, input)
    status, _headers, body = _fetch(url, headers={"Authorization": f"Bearer {token}"})
    if status >= 400:
        raise AdapterError(f"vercel deployments returned HTTP {status}")
    payload = _json_body(body) or {}
    deployments = payload.get("deployments", []) if isinstance(payload, dict) else []
    return {
        "connector": "vercel-deployments",
        "status": "ok",
        "deployments": deployments,
    }


def _sentry_issues(entry: ConnectorEntry, input: dict[str, Any]) -> dict[str, Any]:
    dsn = input.get("dsn")
    if not dsn:
        return {
            "connector": "sentry-issues",
            "status": "degraded",
            "reason": "missing credentials",
            "issues": [],
        }
    url = _build_url(entry, input)
    status, _headers, body = _fetch(
        url, headers={"X-Sentry-Auth": f"Sentry sentry_key={dsn}"}
    )
    if status >= 400:
        raise AdapterError(f"sentry issues returned HTTP {status}")
    payload = _json_body(body) or []
    issues = payload if isinstance(payload, list) else []
    return {
        "connector": "sentry-issues",
        "status": "ok",
        "issues": issues,
    }


def _neon_projects(entry: ConnectorEntry, input: dict[str, Any]) -> dict[str, Any]:
    api_key = input.get("api_key")
    if not api_key:
        return {
            "connector": "neon-projects",
            "status": "degraded",
            "reason": "missing credentials",
            "projects": [],
        }
    url = _build_url(entry, input)
    status, _headers, body = _fetch(url, headers={"Authorization": f"Bearer {api_key}"})
    if status >= 400:
        raise AdapterError(f"neon projects returned HTTP {status}")
    payload = _json_body(body) or {}
    projects = payload.get("projects", []) if isinstance(payload, dict) else []
    return {
        "connector": "neon-projects",
        "status": "ok",
        "projects": projects,
    }


def _postman_collections(
    entry: ConnectorEntry, input: dict[str, Any]
) -> dict[str, Any]:
    api_key = input.get("api_key")
    if not api_key:
        return {
            "connector": "postman-collections",
            "status": "degraded",
            "reason": "missing credentials",
            "collections": [],
        }
    url = _build_url(entry, input)
    status, _headers, body = _fetch(url, headers={"Authorization": f"Bearer {api_key}"})
    if status >= 400:
        raise AdapterError(f"postman collections returned HTTP {status}")
    payload = _json_body(body) or {}
    collections = payload.get("collections", []) if isinstance(payload, dict) else []
    return {
        "connector": "postman-collections",
        "status": "ok",
        "collections": collections,
    }


_ADAPTERS: dict[str, Any] = {
    "supabase-health": _supabase_health,
    "stripe-checkout-sessions": _stripe_checkout_sessions,
    "linear-issues": _linear_issues,
    "github-repos": _github_repos,
    "vercel-deployments": _vercel_deployments,
    "sentry-issues": _sentry_issues,
    "neon-projects": _neon_projects,
    "postman-collections": _postman_collections,
}


def read_connector(
    connector_id: str, entry: ConnectorEntry, input: dict[str, Any]
) -> Any:
    """Run the read-only adapter for *connector_id*.

    Degrades gracefully without credentials: connectors that require
    credentials return a degraded payload when credentials are absent
    instead of raising.
    """
    adapter = _ADAPTERS.get(connector_id)
    if adapter is None:
        raise AdapterError(f"no adapter for connector: {connector_id!r}")
    return adapter(entry, input)


ADAPTERS = _ADAPTERS

__all__ = [
    "ADAPTERS",
    "DEFAULT_TIMEOUT",
    "AdapterError",
    "read_connector",
]
