import pytest
from cloneledger.ids import (
    build_uuid7,
    derived_id,
    encode_label_code,
    new_label_code,
    normalize_label_code,
    uuid7,
)
from hypothesis import given
from hypothesis import strategies as st


@given(st.integers(0, 2**48 - 1), st.integers(0, 2**74 - 1))
def test_uuid7_layout(unix_ms: int, random_bits: int) -> None:
    value = build_uuid7(unix_ms, random_bits)
    assert value.version == 7
    assert value.variant == "specified in RFC 4122"
    assert value.int >> 80 == unix_ms


def test_uuid7_sorts_by_time() -> None:
    assert build_uuid7(1, 2**74 - 1) < build_uuid7(2, 0)
    assert uuid7() != uuid7()


def test_derived_id_is_stable_and_specific() -> None:
    assert derived_id("a", 1) == derived_id("a", 1)
    assert derived_id("a", 1) != derived_id("a", 2)


@given(st.integers(0, 2**40 - 1))
def test_label_codes_survive_reading(value: int) -> None:
    code = encode_label_code(value)
    assert len(code) == 8
    assert normalize_label_code(code.lower()) == code


def test_label_code_accepts_common_misreadings() -> None:
    assert normalize_label_code(" oil0-abcd ") == "0110ABCD"
    assert normalize_label_code(new_label_code())


@pytest.mark.parametrize("text", ["", "ABC", "ABCDEFGU", "ABCDEFGHJ"])
def test_bad_label_codes_are_rejected(text: str) -> None:
    with pytest.raises(ValueError, match="not a valid label code"):
        normalize_label_code(text)
