"""Catalog loader for the connector bridge.

Loads ``catalog.json`` and exposes the connector registry, profiles,
and security rules as typed structures. All loading is additive and
read-only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).parent / "catalog.json"


@dataclass(frozen=True)
class ConnectorEntry:
    id: str
    display_name: str
    kind: str
    category: str
    endpoint: str
    auth: str
    requires_credentials: bool
    degraded_without_credentials: bool
    read_fields: list[str]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConnectorEntry:
        return cls(
            id=data["id"],
            display_name=data["display_name"],
            kind=data["kind"],
            category=data["category"],
            endpoint=data["endpoint"],
            auth=data["auth"],
            requires_credentials=bool(data.get("requires_credentials", False)),
            degraded_without_credentials=bool(
                data.get("degraded_without_credentials", True)
            ),
            read_fields=list(data.get("read_fields", [])),
        )


@dataclass(frozen=True)
class ProfileEntry:
    name: str
    connectors: list[str]
    description: str

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any]) -> ProfileEntry:
        return cls(
            name=name,
            connectors=list(data.get("connectors", [])),
            description=data.get("description", ""),
        )


@dataclass(frozen=True)
class SecurityRules:
    credentials_in_source: bool
    bridge_receipt_required: bool
    external_write_requires_source_bound_authorization: bool

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SecurityRules:
        return cls(
            credentials_in_source=bool(data.get("credentials_in_source", False)),
            bridge_receipt_required=bool(data.get("bridge_receipt_required", True)),
            external_write_requires_source_bound_authorization=bool(
                data.get("external_write_requires_source_bound_authorization", True)
            ),
        )


@dataclass(frozen=True)
class Catalog:
    schema_version: str
    connectors: dict[str, ConnectorEntry]
    profiles: dict[str, ProfileEntry]
    security_rules: SecurityRules

    @classmethod
    def load(cls, path: Path = CATALOG_PATH) -> Catalog:
        raw = json.loads(path.read_text(encoding="utf-8"))
        connectors = {
            entry.id: entry
            for entry in (
                ConnectorEntry.from_dict(item) for item in raw.get("connectors", [])
            )
        }
        profiles = {
            name: ProfileEntry.from_dict(name, data)
            for name, data in raw.get("profiles", {}).items()
        }
        return cls(
            schema_version=raw.get("schema_version", "1.0"),
            connectors=connectors,
            profiles=profiles,
            security_rules=SecurityRules.from_dict(raw.get("security_rules", {})),
        )


def load_catalog(path: Path = CATALOG_PATH) -> Catalog:
    """Load the connector catalog from *path*."""
    return Catalog.load(path)


# Eagerly loaded module-level catalog (importable as ``CATALOG``).
CATALOG = load_catalog()
PROFILES = CATALOG.profiles
SECURITY_RULES = CATALOG.security_rules

__all__ = [
    "CATALOG",
    "CATALOG_PATH",
    "PROFILES",
    "SECURITY_RULES",
    "Catalog",
    "ConnectorEntry",
    "ProfileEntry",
    "SecurityRules",
    "load_catalog",
]
