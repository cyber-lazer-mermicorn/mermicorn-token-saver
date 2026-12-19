"""Receipt attestation for token-saver connector bridge reads.

Every read through :mod:`mermicorn_token_saver.connector_bridge.dispatch` produces a content-digest
JSON receipt. The receipt is canonical JSON (sorted keys), carries an
RFC3339 timestamp, a SHA-256 digest over the material (the connector
input + result), and a bounded age so stale receipts cannot be
replayed indefinitely.

Security posture:
    * ``schema_version`` pins the receipt format.
    * ``result_state`` is restricted to ``success`` or ``error``.
    * ``external_action_authorized`` is always ``False`` for reads.
    * ``material_sha256`` digests only the material (input + result),
      excluding the recognized credential input fields at dispatch.
    * Error-state receipts are produced for failed reads so failures
      are auditable too.

Receipt age bounds are -300 seconds (clock skew tolerance) to
86400 seconds (24 hours).
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any

SCHEMA_VERSION = "1.0"

RESULT_SUCCESS = "success"
RESULT_ERROR = "error"

VALID_RESULT_STATES = frozenset({RESULT_SUCCESS, RESULT_ERROR})

# Age bounds in seconds. A receipt may be up to 5 minutes in the future
# (clock skew tolerance) and up to 24 hours old.
MAX_RECEIPT_AGE_SECONDS = 86400
CLOCK_SKEW_TOLERANCE_SECONDS = 300


class ReceiptError(Exception):
    """Raised when a receipt cannot be built or validated."""


def canonical_json(value: Any) -> str:
    """Serialize *value* to canonical JSON with sorted keys.

    This format uses UTF-8 and explicit ensure_ascii=False across environments.
    Canonical JSON is deterministic: keys are sorted recursively and
    whitespace is minimized so the same value always produces the same
    byte string. This is what gets hashed for ``material_sha256``.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def material_sha256(material: Any) -> str:
    """Return the SHA-256 hex digest of the canonical JSON of *material*.

    Callers must remove credentials before passing material to this function.
    """
    return hashlib.sha256(canonical_json(material).encode("utf-8")).hexdigest()


def _now_rfc3339() -> str:
    """Return the current UTC time as an RFC3339 timestamp with 'Z' suffix."""
    return _dt.datetime.now(_dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse_rfc3339(value: str) -> float:
    """Parse an RFC3339 timestamp to a Unix epoch float (seconds)."""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = _dt.datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_dt.UTC)
    return dt.timestamp()


@dataclass(frozen=True)
class ReadReceipt:
    """An immutable read receipt."""

    schema_version: str
    connector_id: str
    operation: str
    timestamp: str
    result_state: str
    external_action_authorized: bool
    material_sha256: str
    age_seconds: float | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema_version": self.schema_version,
            "connector_id": self.connector_id,
            "operation": self.operation,
            "timestamp": self.timestamp,
            "result_state": self.result_state,
            "external_action_authorized": self.external_action_authorized,
            "material_sha256": self.material_sha256,
        }
        if self.age_seconds is not None:
            data["age_seconds"] = self.age_seconds
        if self.error is not None:
            data["error"] = self.error
        return data


def build_read_receipt(
    *,
    connector_id: str,
    operation: str,
    material: Any,
    result_state: str = RESULT_SUCCESS,
    error: str | None = None,
    timestamp: str | None = None,
    age_seconds: float | None = None,
    external_action_authorized: bool = False,
) -> ReadReceipt:
    """Build a content-digest read receipt.

    Parameters:
        connector_id: The catalog connector identifier being read.
        operation: The operation performed (e.g. ``read``).
        material: The connector input + result to digest (never secrets).
        result_state: ``success`` or ``error``.
        error: Optional error message for error-state receipts.
        timestamp: Optional RFC3339 timestamp (defaults to now).
        age_seconds: Optional receipt age in seconds (validated against
            bounds if provided).
        external_action_authorized: Must be ``False`` for reads.

    Returns:
        An immutable :class:`ReadReceipt`.

    Raises:
        ReceiptError: If ``result_state`` is invalid or
            ``external_action_authorized`` is ``True`` for a read.
    """
    if result_state not in VALID_RESULT_STATES:
        raise ReceiptError(f"invalid result_state: {result_state!r}")
    if external_action_authorized is not False:
        raise ReceiptError("external_action_authorized must be False for reads")

    if timestamp is None:
        timestamp = _now_rfc3339()

    digest = material_sha256(material)

    return ReadReceipt(
        schema_version=SCHEMA_VERSION,
        connector_id=connector_id,
        operation=operation,
        timestamp=timestamp,
        result_state=result_state,
        external_action_authorized=external_action_authorized,
        material_sha256=digest,
        age_seconds=age_seconds,
        error=error,
    )


def validate_read_receipt(
    receipt: dict[str, Any] | ReadReceipt,
    *,
    now: float | None = None,
    max_age_seconds: float = MAX_RECEIPT_AGE_SECONDS,
    clock_skew_tolerance_seconds: float = CLOCK_SKEW_TOLERANCE_SECONDS,
) -> None:
    """Validate a receipt dict or :class:`ReadReceipt`.

    This validates structure and age, not signer identity or the original material.

    Checks:
        * ``schema_version`` matches the pinned version.
        * ``result_state`` is ``success`` or ``error``.
        * ``external_action_authorized`` is ``False``.
        * ``material_sha256`` is a lowercase SHA-256 hex digest.
        * ``timestamp`` is valid RFC3339 and within age bounds:
          ``-clock_skew_tolerance`` to ``+max_age_seconds`` seconds.

    Raises:
        ReceiptError: If any check fails.
    """
    if now is None:
        now = time.time()

    if isinstance(receipt, ReadReceipt):
        data = receipt.to_dict()
    else:
        data = dict(receipt)

    schema_version = data.get("schema_version")
    if schema_version != SCHEMA_VERSION:
        raise ReceiptError(f"unsupported schema_version: {schema_version!r}")

    result_state = data.get("result_state")
    if result_state not in VALID_RESULT_STATES:
        raise ReceiptError(f"invalid result_state: {result_state!r}")

    if data.get("external_action_authorized") is not False:
        raise ReceiptError("external_action_authorized must be False for reads")

    digest = data.get("material_sha256")
    if (not isinstance(digest, str) or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)):
        raise ReceiptError("material_sha256 must be a lowercase SHA-256 hex digest")

    timestamp = data.get("timestamp")
    if not isinstance(timestamp, str):
        raise ReceiptError("timestamp is missing")

    try:
        receipt_time = _parse_rfc3339(timestamp)
    except (ValueError, TypeError) as exc:
        raise ReceiptError(f"invalid timestamp RFC3339: {timestamp!r}") from exc

    age = now - receipt_time
    if age < -clock_skew_tolerance_seconds:
        raise ReceiptError(f"receipt timestamp is too far in the future: {age:.1f}s")
    if age > max_age_seconds:
        raise ReceiptError(f"receipt is too old: {age:.1f}s (max {max_age_seconds}s)")
