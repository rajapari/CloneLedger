"""Labels for thermal printers that speak ZPL: 50 x 25 mm at 203 dpi."""

from collections.abc import Iterable

from cloneledger.labels.model import Label, label_url, printable_lines


def render_zpl(labels: Iterable[Label], trace_base_url: str) -> str:
    return "\n".join(_render(label, trace_base_url) for label in labels)


def _render(label: Label, trace_base_url: str) -> str:
    fields = [
        "^XA^CI28^PW400^LL200",
        # Error correction M: the code stays readable with smudges from ethanol wipes.
        f"^FO12,20^BQN,2,4^FH^FDMA,{_escape(label_url(trace_base_url, label.code))}^FS",
        f"^FO172,24^A0N,44,40^FH^FD{_escape(label.code)}^FS",
    ]
    for row, line in enumerate(printable_lines(label)[:2]):
        fields.append(f"^FO172,{80 + row * 52}^A0N,24,22^FB220,2^FH^FD{_escape(line)}^FS")
    return "".join([*fields, "^XZ"])


def _escape(text: str) -> str:
    """`^FH` reads _XX as a byte, so names cannot smuggle in printer commands."""
    return text.replace("_", "_5F").replace("^", "_5E").replace("~", "_7E").replace("\\", "_5C")
