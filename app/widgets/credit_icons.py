"""Small line icons for roles shown on the CAIST credits page."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF


_STROKES = {
    "award": (
        ((7, 14), (5, 22), (9, 20), (12, 22), (12, 16)),
        ((17, 14), (19, 22), (15, 20), (12, 22)),
    ),
    "qa": (
        ((4, 4), (20, 4), (20, 16), (4, 16), (4, 4)),
        ((8, 10), (11, 13), (16, 8)),
        ((9, 20), (15, 20)),
        ((12, 16), (12, 20)),
    ),
    "project": (
        ((8, 3), (16, 3), (16, 9), (8, 9), (8, 3)),
        ((12, 9), (12, 13)),
        ((5, 16), (5, 13), (19, 13), (19, 16)),
        ((2, 16), (8, 16), (8, 21), (2, 21), (2, 16)),
        ((16, 16), (22, 16), (22, 21), (16, 21), (16, 16)),
    ),
    "code": (
        ((8, 7), (3, 12), (8, 17)),
        ((16, 7), (21, 12), (16, 17)),
        ((14, 5), (10, 19)),
    ),
    "lecturer": (
        ((2, 9), (12, 4), (22, 9), (12, 14), (2, 9)),
        ((6, 11), (6, 17), (12, 20), (18, 17), (18, 11)),
        ((22, 9), (22, 16)),
    ),
}


def credit_icon(kind: str, size: int, color: str) -> QPixmap:
    """Draw a role icon on a transparent, high-density pixmap."""
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    painter.setPen(QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine,
                       Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    for stroke in _STROKES[kind]:
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in stroke]))
    if kind == "award":
        painter.drawEllipse(QRectF(5, 2, 14, 14))
        painter.drawEllipse(QRectF(9, 6, 6, 6))
    painter.end()
    return pixmap
