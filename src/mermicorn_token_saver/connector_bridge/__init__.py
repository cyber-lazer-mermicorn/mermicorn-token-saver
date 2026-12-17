"""Connector bridge with SHA-256 receipt attestation.

Read-only connectors for the token saver. Every read produces a receipt
with a SHA-256 content digest and never stores material.
"""

from .adapters import ADAPTERS
from .catalog import CATALOG, PROFILES, SECURITY_RULES, load_catalog
from .dispatch import BridgeError, ReadResult, execute_read
from .receipts import (
    SCHEMA_VERSION,
    ReadReceipt,
    ReceiptError,
    build_read_receipt,
    canonical_json,
    material_sha256,
    validate_read_receipt,
)

__all__ = [
    "ADAPTERS",
    "CATALOG",
    "PROFILES",
    "SCHEMA_VERSION",
    "SECURITY_RULES",
    "BridgeError",
    "ReadReceipt",
    "ReadResult",
    "ReceiptError",
    "build_read_receipt",
    "canonical_json",
    "execute_read",
    "load_catalog",
    "material_sha256",
    "validate_read_receipt",
]
