"""The tamper-evident hash chain over an organization's events."""

import hashlib
import json
from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import UUID

GENESIS_HASH = "0" * 64


def canonical_json(value: Any) -> str:
    """One exact text form per value: sorted keys, no spaces, UTC times, no floats."""
    return json.dumps(_canonical(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def chain_hash(prev_hash: str, body: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + canonical_json(body)).encode()).hexdigest()


def _canonical(value: Any) -> Any:
    match value:
        case None | bool() | int():
            return value
        case Enum():
            return _canonical(value.value)
        case str():
            return value
        case float():
            raise TypeError("floats have no canonical form; use Decimal")
        case UUID():
            return str(value)
        case datetime():
            if value.tzinfo is None:
                raise TypeError("datetimes must carry a time zone")
            return value.astimezone(UTC).isoformat(timespec="microseconds")
        case dict():
            return {str(key): _canonical(item) for key, item in value.items()}
        case list() | tuple():
            return [_canonical(item) for item in value]
    raise TypeError(f"cannot canonicalize {type(value).__name__}")
