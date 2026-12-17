"""Labels on A4 sheets: 24 per page, 70 x 37 mm each, 3 across."""

from collections.abc import Sequence
from io import BytesIO

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

from cloneledger.labels.model import Label, label_url, printable_lines

COLUMNS, ROWS = 3, 8
WIDTH, HEIGHT = 70 * mm, 37 * mm
_MARGIN_Y = (A4[1] - ROWS * HEIGHT) / 2
_QR_SIZE = 27 * mm
_PADDING = 4 * mm


def render_pdf(labels: Sequence[Label], trace_base_url: str) -> bytes:
    buffer = BytesIO()
    canvas = Canvas(buffer, pagesize=A4)
    for index, label in enumerate(labels):
        place = index % (COLUMNS * ROWS)
        if index and place == 0:
            canvas.showPage()
        row, column = divmod(place, COLUMNS)
        _draw(
            canvas,
            label,
            trace_base_url,
            x=column * WIDTH,
            y=A4[1] - _MARGIN_Y - (row + 1) * HEIGHT,
        )
    canvas.save()
    return buffer.getvalue()


def _draw(canvas: Canvas, label: Label, trace_base_url: str, *, x: float, y: float) -> None:
    widget = QrCodeWidget(label_url(trace_base_url, label.code), barLevel="M")
    left, bottom, right, top = widget.getBounds()
    scale = _QR_SIZE / (right - left), _QR_SIZE / (top - bottom)
    drawing = Drawing(_QR_SIZE, _QR_SIZE, transform=[scale[0], 0, 0, scale[1], 0, 0])
    drawing.add(widget)
    renderPDF.draw(drawing, canvas, x + _PADDING, y + (HEIGHT - _QR_SIZE) / 2)

    text_x = x + _PADDING + _QR_SIZE + 2 * mm
    text_width = x + WIDTH - _PADDING - text_x
    text_y = y + HEIGHT - 10 * mm
    canvas.setFont("Courier-Bold", 14)
    canvas.drawString(text_x, text_y, label.code)
    canvas.setFont("Helvetica", 8)
    for line in printable_lines(label)[:2]:
        for part in simpleSplit(line, "Helvetica", 8, text_width)[:2]:
            text_y -= 4.2 * mm
            canvas.drawString(text_x, text_y, part)
