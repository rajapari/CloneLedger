"""What goes on a label.

A label holds names, dates and codes but no words, so nothing on it needs translating.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Label:
    code: str
    lines: tuple[str, ...]
    """Up to two lines of text, most important first."""


def label_url(trace_base_url: str, code: str) -> str:
    return f"{trace_base_url.rstrip('/')}/l/{code}"


def printable_lines(label: Label) -> list[str]:
    """Lines the built-in printer fonts can draw.

    They have no Indic scripts. Such a line is left out, since wrong glyphs are worse than
    none. The code is always printed.
    """
    return [line for line in label.lines if line and line.isprintable() and _is_latin(line)]


def _is_latin(text: str) -> bool:
    try:
        text.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True
