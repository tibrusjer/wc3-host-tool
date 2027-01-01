"""The program's icon, a shield with the host's crown, drawn in code for every size.

`python -m wc3host.ui.icon assets/icon.ico` writes the file that the .exe is built with.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def _shield(inset: float) -> QPainterPath:
    """On a canvas of 100 by 100."""
    left, right, top, bottom = 8 + inset, 92 - inset, 5 + inset, 97 - inset * 1.25
    path = QPainterPath(QPointF(50, top))
    path.cubicTo(62, top + 7, 78, top + 9, right, top + 8)
    path.cubicTo(right + 1, 52, right - 8, 78, 50, bottom)
    path.cubicTo(left + 8, 78, left - 1, 52, left, top + 8)
    path.cubicTo(22, top + 9, 38, top + 7, 50, top)
    path.closeSubpath()
    return path


def _crown(small: bool) -> QPainterPath:
    path = QPainterPath(QPointF(27, 66))
    for x, y in ((22, 35), (37, 48), (50, 27), (63, 48), (78, 35), (73, 66)):
        path.lineTo(x, y)
    path.closeSubpath()
    if not small:  # jewels and the band only blur a tiny icon
        for x, y in ((22, 33), (50, 25), (78, 33)):
            ball = QPainterPath()
            ball.addEllipse(QPointF(x, y), 4.6, 4.6)
            path = path.united(ball)
        band = QPainterPath()
        band.addRoundedRect(QRectF(32, 70, 36, 6), 2, 2)
        path.addPath(band)
    return path


def _gradient(*colours: str) -> QLinearGradient:
    fill = QLinearGradient(0, 5, 0, 95)
    for i, colour in enumerate(colours):
        fill.setColorAt(i / (len(colours) - 1), QColor(colour))
    return fill


def draw(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    small = size < 32
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 100, size / 100)
    painter.setPen(QPen(QColor("#2a1c08"), 2.5))
    painter.setBrush(_gradient("#ffe08a", "#d99a2b", "#8a5514"))
    painter.drawPath(_shield(0))
    painter.setPen(Qt.PenStyle.NoPen if small else QPen(QColor("#3a2508"), 1.5))
    painter.setBrush(_gradient("#2f6fb5", "#173f74", "#0b1f40"))
    painter.drawPath(_shield(9 if small else 8))
    painter.setPen(Qt.PenStyle.NoPen if small else QPen(QColor("#3a2508"), 1.5))
    painter.setBrush(QColor("#ffd766") if small else _gradient("#fff0b0", "#f6c64f", "#b9781d"))
    painter.drawPath(_crown(small))
    painter.end()
    return image


def app_icon() -> QIcon:
    icon = QIcon()
    for size in SIZES:
        icon.addPixmap(QPixmap.fromImage(draw(size)))
    return icon


def ico(sizes: tuple[int, ...] = SIZES) -> bytes:
    """A Windows icon file with one PNG per size."""
    pictures = []
    for size in sizes:
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        draw(size).save(buffer, "PNG")
        pictures.append(bytes(buffer.data()))
    head, at = struct.pack("<3H", 0, 1, len(sizes)), 6 + 16 * len(sizes)
    for size, picture in zip(sizes, pictures):
        head += struct.pack("<4B2H2I", size % 256, size % 256, 0, 0, 1, 32, len(picture), at)
        at += len(picture)
    return head + b"".join(pictures)


if __name__ == "__main__":
    target = Path(sys.argv[1])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(ico())
    draw(256).save(str(target.with_suffix(".png")))
