"""Read-only connectors for the connector bridge.

Each adapter performs a read-only fetch against a third-party service
using only the Python standard library (``urllib`` / ``http``).

Adapters degrade gracefully without credentials: when a connector
requires credentials that are absent, the adapter returns a degraded
payload rather than raising. No secrets are ever stored or logged.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .catalog import ConnectorEntry

DEFAULT_TIMEOUT = 10


class AdapterError(Exception):
    """Raised when an adapter cannot complete a read."""


class AdapterTransportError(AdapterError):
    """The request could not reach or read from the provider."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Do not forward provider credentials to a redirect destination."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    data: bytes | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[int, dict[str, str], bytes]:
    """Perform an HTTP request using stdlib urllib.

    Returns ``(status, headers, body)``.
    """
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, dict(resp.headers), body
    except urllib.error.HTTPError as exc:
        with exc:
            if 300 <= exc.code < 400:
                raise AdapterError("provider redirect refused") from exc
            return exc.code, dict(exc.headers), b""
    except (urllib.error.URLError, TimeoutError) as exc:
        raise AdapterTransportError("provider transport failed") from exc


def _json_body(body: bytes) -> Any:
    try:
        return json.loads(body.decode("utf-8")) if body else None
    except (ValueError, UnicodeDecodeError) as exc:
        raise AdapterError(f"invalid JSON body: {exc}") from exc


def _build_url(entry: ConnectorEntry, input: dict[str, Any]) -> str:
    """Build the request URL from the catalog endpoint and input params."""
    consumed: set[str] = set()

    def substitute(match: re.Match[str]) -> str:
        key = match.group(1)
        value = input.get(key)
        if (key in _CREDENTIAL_KEYS or not isinstance(value, str)
                or not value or value in {".", ".."}):
            raise AdapterError("missing or invalid path parameter")
        consumed.add(key)
        return urllib.parse.quote(value, safe="")

    endpoint = re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", substitute, entry.endpoint)
    params = {k: v for k, v in input.items()
              if k not in _CREDENTIAL_KEYS and k not in consumed}
    if params:
        separator = "&" if "?" in endpoint else "?"
        endpoint = f"{endpoint}{separator}{urllib.parse.urlencode(params, doseq=True)}"
    return endpoint


def _auth_headers(entry: ConnectorEntry, input: dict[str, Any]) -> dict[str, str]:
    """Build authorization headers without embedding credentials in source."""
    headers: dict[str, str] = {"Accept": "application/json"}
    cred_key = _CREDENTIAL_KEYS.get(entry.auth)
    if cred_key and input.get(cred_key):
        token = str(input[cred_key])
        if entry.id == "linear-issues":
            # Linear personal API keys are sent without the OAuth Bearer prefix.
            headers["Authorization"] = token
        elif entry.id == "postman-collections":
            headers["X-API-Key"] = token
        elif entry.auth == "api_key" or entry.auth == "secret_key":
            headers["Authorization"] = f"Bearer {token}"
        elif entry.auth == "token":
            scheme = "Bearer" if entry.id in {"vercel-deployments", "sentry-issues"} else "token"
            headers["Authorization"] = f"{scheme} {token}"
        elif entry.auth == "dsn":
            headers["X-Sentry-Auth"] = f"Sentry sentry_key={token}"
    return headers


_CREDENTIAL_KEYS = {
    "api_key": "api_key",
    "secret_key": "secret_key",
    "token": "token",
    "dsn": "dsn",
    "access_key": "access_key",
}


# ── Per-connector adapters ──────────────────────────────────────────────


def _supabase_health(entry: ConnectorEntry, input: dict[str, Any]) -> dict[str, Any]:
    if not input.get("api_key"):
        return {"connector": "supabase-health", "status": "degraded",
                "reason": "missing credentials"}
    project_id = input.get("project_id")
    if not isinstance(project_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", project_id):
        raise AdapterError("missing or invalid project_id")
    services = input.get("services")
    if not ((isinstance(services, str) and services.strip()) or
            (isinstance(services, (list, tuple)) and services and
             all(isinstance(s, str) and s.strip() for s in services))):
        raise AdapterError("missing or invalid services")
    url = _build_url(entry, input)
    status, _headers, body = _fetch(url, headers=_auth_headers(entry, input))
    if status != 200:
        raise AdapterError(f"supabase health returned HTTP {status}")
    payload = _json_body(body)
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
    status, _headers, body = _fetch(url, headers=_auth_headers(entry, input))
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
    # GraphQL inputs belong in variables, not URL parameters or query text.
    first = input.get("first", 5)
    after = input.get("after")
    if type(first) is not int or not 1 <= first <= 100:
        raise AdapterError("invalid Linear page size")
    if after is not None and (not isinstance(after, str) or not after):
        raise AdapterError("invalid Linear cursor")
    if set(input) - {"api_key", "first", "after"}:
        raise AdapterError("unsupported Linear input")
    query = (
        "query Issues($first: Int!, $after: String) { "
        "issues(first: $first, after: $after) { "
        "nodes { id identifier title priority state { name } } "
        "pageInfo { hasNextPage endCursor } } }"
    )
    body = json.dumps({"query": query, "variables": {"first": first, "after": after}}).encode("utf-8")
    headers = _auth_headers(entry, input)
    headers["Content-Type"] = "application/json"
    status, _headers, response = _fetch(url, data=body, method="POST", headers=headers)
    if status != 200:
        raise AdapterError(f"linear issues returned HTTP {status}")
    payload = _json_body(response)
    if not isinstance(payload, dict) or payload.get("errors"):
        raise AdapterError("Linear GraphQL response failed")
    data = payload.get("data")
    connection = data.get("issues") if isinstance(data, dict) else None
    if not isinstance(connection, dict) or not isinstance(connection.get("nodes"), list):
        raise AdapterError("invalid Linear issues response")
    issues = connection["nodes"]
    page_info = connection.get("pageInfo")
    if not isinstance(page_info, dict) or type(page_info.get("hasNextPage")) is not bool:
        raise AdapterError("invalid Linear pagination response")
    return {
        "connector": "linear-issues",
        "status": "ok",
        "issues": issues,
        "page_info": page_info,
    }


def _github_repos(entry: ConnectorEntry, input: dict[str, Any]) -> dict[str, Any]:
    url = _build_url(entry, input)
    headers = _auth_headers(entry, input)
    headers["Accept"] = "application/vnd.github+json"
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
    status, _headers, body = _fetch(url, headers=_auth_headers(entry, input))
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
    if not input.get("token"):
        return {
            "connector": "sentry-issues",
            "status": "degraded",
            "reason": "missing bearer token (DSN is not read authorization)",
            "issues": [],
        }
    organization = input.get("organization_id_or_slug")
    if not isinstance(organization, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", organization):
        raise AdapterError("missing or invalid Sentry organization")
    url = _build_url(entry, input)
    status, _headers, body = _fetch(
        url, headers=_auth_headers(entry, input)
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
    status, _headers, body = _fetch(url, headers=_auth_headers(entry, input))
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
    status, _headers, body = _fetch(url, headers=_auth_headers(entry, input))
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
