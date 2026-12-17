"""Identifiers: UUIDv7 primary keys, derived IDs and printed label codes."""

import secrets
import time
from uuid import UUID, uuid5

# Crockford base32 leaves out I, L, O and U.
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
LABEL_CODE_LENGTH = 8

_DERIVED_NAMESPACE = UUID("6f0b5c0e-3a53-5a0e-9b8e-0c1ed6e7c001")
_DECODE_ALIASES = str.maketrans({"I": "1", "L": "1", "O": "0", "-": None, " ": None})


def build_uuid7(unix_ms: int, random_bits: int) -> UUID:
    """Assemble a UUIDv7 from a millisecond timestamp and 74 random bits."""
    rand_a = (random_bits >> 62) & 0xFFF
    rand_b = random_bits & ((1 << 62) - 1)
    value = (unix_ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76 | rand_a << 64 | 0b10 << 62 | rand_b
    return UUID(int=value)


def uuid7() -> UUID:
    return build_uuid7(time.time_ns() // 1_000_000, secrets.randbits(74))


def derived_id(*parts: object) -> UUID:
    """A stable ID computed from its parts.

    Projection rows that have no ID in the event payload use this, so that a rebuild
    produces the same rows.
    """
    return uuid5(_DERIVED_NAMESPACE, "|".join(str(part) for part in parts))


def encode_label_code(value: int) -> str:
    chars = []
    for _ in range(LABEL_CODE_LENGTH):
        value, digit = divmod(value, 32)
        chars.append(CROCKFORD[digit])
    return "".join(reversed(chars))


def new_label_code() -> str:
    return encode_label_code(secrets.randbits(5 * LABEL_CODE_LENGTH))


def label_code_for(item_id: UUID) -> str:
    """The code of an item whose label is printed after it is recorded.

    It comes from the random bits of the ID, so a resent request gets the same code.
    """
    return encode_label_code(item_id.int & (32**LABEL_CODE_LENGTH - 1))


def normalize_label_code(text: str) -> str:
    """Turn a scanned or hand-typed code into its canonical form, or raise ValueError."""
    code = text.strip().upper().translate(_DECODE_ALIASES)
    if len(code) != LABEL_CODE_LENGTH or any(char not in CROCKFORD for char in code):
        raise ValueError(f"not a valid label code: {text!r}")
    return code
