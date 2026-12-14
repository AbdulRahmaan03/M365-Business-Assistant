"""Small parsers shared by the adapters: Graph's address and time shapes into plain values."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .types import Json


@dataclass(frozen=True, slots=True)
class Address:
    name: str
    email: str


def address(value: Any) -> Address | None:
    """{"emailAddress": {"name": ..., "address": ...}} as an Address, or None when it has no address."""
    inner = value.get("emailAddress") if isinstance(value, dict) else None
    if not isinstance(inner, dict):
        return None
    email = str(inner.get("address") or "").strip()
    name = str(inner.get("name") or "").strip()
    return Address(name or email, email) if email or name else None


def addresses(values: Any) -> tuple[Address, ...]:
    found = (address(v) for v in values) if isinstance(values, list) else ()
    return tuple(a for a in found if a is not None)


def text(item: Json, key: str) -> str:
    value = item.get(key)
    return value if isinstance(value, str) else ""


def removed(item: Json) -> bool:
    """Delta queries mark deleted or moved items with @removed."""
    return "@removed" in item
