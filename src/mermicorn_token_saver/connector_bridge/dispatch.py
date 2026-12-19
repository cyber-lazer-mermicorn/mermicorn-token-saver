"""Read dispatcher for the token-saver connector bridge.

``execute_read`` validates a connector against the catalog, runs the
matching stdlib adapter, and builds + validates a content-digest receipt for
every read. Unknown connectors are rejected outright.

All reads are read-only. External writes always require source-bound
authorization (per the catalog security rules) and are not supported
by this dispatcher.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .adapters import _CREDENTIAL_KEYS, read_connector
from .catalog import ConnectorEntry, load_catalog
from .receipts import (
    ReceiptError,
    build_read_receipt,
    validate_read_receipt,
)

CATALOG = load_catalog()


class BridgeError(Exception):
    """Raised when a bridge read cannot be completed."""


@dataclass(frozen=True)
class ReadResult:
    """Result of a dispatcher read, including its attestation receipt."""

    connector_id: str
    operation: str
    result_state: str
    data: Any
    receipt: dict[str, Any]
    error: str | None = None
    degraded: bool = False


def execute_read(
    connector_id: str,
    *,
    operation: str = "read",
    input: dict[str, Any] | None = None,
    now: float | None = None,
    catalog: Any | None = None,
) -> ReadResult:
    """Execute a read-only connector operation with receipt attestation.

    Parameters:
        connector_id: The catalog connector identifier to read.
        operation: The operation name (default ``read``).
        input: Optional connector input (query params, body, etc.).
        now: Optional clock override (seconds since epoch) for receipt
            age validation.
        catalog: Optional catalog override (defaults to the module
            catalog).

    Returns:
        A :class:`ReadResult` containing the read data and a validated
        content-digest receipt.

    Raises:
        BridgeError: If the connector is unknown, the read fails, or
            the receipt cannot be built/validated.
    """
    if catalog is None:
        catalog = CATALOG

    entry: ConnectorEntry | None = catalog.connectors.get(connector_id)
    if entry is None:
        raise BridgeError(f"unknown connector: {connector_id!r}")

    if entry.kind != "read-only":
        raise BridgeError(
            f"connector {connector_id!r} is not read-only (kind={entry.kind!r})"
        )

    if input is None:
        input = {}

    degraded = False
    data: Any = None
    error: str | None = None

    try:
        data = read_connector(connector_id, entry, input or {})
        degraded = _is_degraded(entry, data)
    except Exception as exc:  # noqa: BLE001 -- degrade gracefully on adapter failure
        error = f"{type(exc).__name__}: connector read failed"
        data = {"connector_id": connector_id, "status": "degraded", "error": error}
        degraded = True

    material = {"input": {k: v for k, v in input.items() if k not in _CREDENTIAL_KEYS},
                "result": data}

    try:
        receipt = build_read_receipt(
            connector_id=connector_id,
            operation=operation,
            material=material,
            result_state="error" if error else "success",
            error=error,
        )
        receipt_dict = receipt.to_dict()
        if now is not None:
            receipt_dict["age_seconds"] = now - _parse_ts(receipt.timestamp)
        validate_read_receipt(receipt_dict, now=now)
    except ReceiptError as exc:
        raise BridgeError(f"receipt attestation failed: {exc}") from exc

    return ReadResult(
        connector_id=connector_id,
        operation=operation,
        result_state="error" if error else "success",
        data=data,
        receipt=receipt_dict,
        error=error,
        degraded=degraded,
    )


def _is_degraded(entry: ConnectorEntry, data: Any) -> bool:
    """Heuristic: a read is degraded when credentials are required but
    the adapter reports missing/invalid credentials."""
    if not entry.requires_credentials:
        return False
    if isinstance(data, dict):
        status = str(data.get("status", "")).lower()
        if "degraded" in status or "missing" in status or "unauthorized" in status:
            return True
    return False


def _parse_ts(timestamp: str) -> float:
    import datetime as _dt

    text = timestamp.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = _dt.datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_dt.UTC)
    return dt.timestamp()
