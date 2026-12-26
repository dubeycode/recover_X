"""Hand-drawn phone illustrations for the "How was the data lost?" tiles.

Everything is painted with QPainter (no image files), so the art scales cleanly and follows the theme.
Each glyph is drawn around (0, 0) in a box of roughly 48 x 48 units.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF

INK = QColor("#b4bfcf")  # glyph colour
INK_DIM = QColor("#6f7b8e")
SCREEN_TOP = QColor("#2e394c")
SCREEN_BOTTOM = QColor("#1d2636")
BLACK_SCREEN = QColor("#06080c")
FRAME = QColor("#0a0f17")
FRAME_EDGE = QColor("#3b475b")


def draw_phone(p: QPainter, body: QRectF, scenario: str) -> None:
    """Phone body, screen, camera and side keys; the glyph is centred in the visible part of the screen."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    # side keys
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(FRAME_EDGE)
    p.drawRoundedRect(QRectF(body.right() - 1, body.top() + 34, 3.5, 22), 1.5, 1.5)
    p.drawRoundedRect(QRectF(body.right() - 1, body.top() + 62, 3.5, 12), 1.5, 1.5)
    # body
    p.setPen(QPen(FRAME_EDGE, 1.6))
    p.setBrush(FRAME)
    p.drawRoundedRect(body, 18, 18)
    screen = body.adjusted(5, 5, -5, -5)
    path = QPainterPath()
    path.addRoundedRect(screen, 14, 14)
    if scenario == "black_screen":
        p.fillPath(path, BLACK_SCREEN)
    else:
        g = QLinearGradient(screen.topLeft(), screen.bottomLeft())
        g.setColorAt(0, SCREEN_TOP)
        g.setColorAt(1, SCREEN_BOTTOM)
        p.fillPath(path, g)
    # camera
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#0d1118") if scenario != "black_screen" else QColor("#1a1f29"))
    p.drawEllipse(QPointF(screen.center().x(), screen.top() + 9), 3, 3)

    p.setClipPath(path)
    centre = QPointF(screen.center().x(), screen.top() + 74)
    if scenario == "broken_screen":
        _cracks(p, centre, screen)
    else:
        p.translate(centre)
        GLYPHS.get(scenario, _question)(p)
    p.restore()


# --- glyphs --------------------------------------------------------------------------------------------------------

def _fill(p: QPainter, path: QPainterPath, color: QColor = INK) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPath(path)


def _pen(p: QPainter, width: float, color: QColor = INK) -> None:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)


def _trash(p: QPainter) -> None:
    folder = QPainterPath()
    folder.moveTo(-22, -12)
    folder.lineTo(-8, -12)
    folder.lineTo(-4, -16)
    folder.lineTo(-22, -16)
    folder.closeSubpath()
    folder.addRoundedRect(QRectF(-22, -12, 44, 32), 5, 5)
    back = QPainterPath()
    back.addRoundedRect(QRectF(-22, -18, 18, 8), 3, 3)
    _fill(p, back.united(folder).simplified(), INK_DIM)
    front = QPainterPath()
    front.addRoundedRect(QRectF(-22, -6, 44, 26), 5, 5)
    _fill(p, front)
    # small bin on the folder
    bin_ = QPainterPath()
    bin_.moveTo(-6, 0)
    bin_.lineTo(6, 0)
    bin_.lineTo(5, 14)
    bin_.lineTo(-5, 14)
    bin_.closeSubpath()
    _fill(p, bin_, SCREEN_BOTTOM)
    _pen(p, 2, SCREEN_BOTTOM)
    p.drawLine(QPointF(-8, -3), QPointF(8, -3))
    p.drawLine(QPointF(-2, -5), QPointF(2, -5))
    _pen(p, 1.2, INK)
    for x in (-2.5, 0, 2.5):
        p.drawLine(QPointF(x, 3), QPointF(x, 11))


def _cloud_path() -> QPainterPath:
    shapes = []
    for rect in (QRectF(-24, -4, 20, 20), QRectF(-13, -16, 26, 26), QRectF(4, -6, 20, 20)):
        e = QPainterPath()
        e.addEllipse(rect)
        shapes.append(e)
    base = QPainterPath()
    base.addRoundedRect(QRectF(-24, 4, 48, 12), 6, 6)
    for s in shapes:
        base = base.united(s)  # united, not one path: overlapping sub-paths would cancel under odd-even fill
    return base


def _no_cloud(p: QPainter) -> None:
    _fill(p, _cloud_path())
    _pen(p, 7, SCREEN_TOP)
    p.drawLine(QPointF(-18, -18), QPointF(22, 22))
    _pen(p, 3)
    p.drawLine(QPointF(-18, -18), QPointF(22, 22))


def _drop(cx: float, cy: float, h: float) -> QPainterPath:
    w = h * 0.62
    d = QPainterPath()
    d.moveTo(cx, cy - h / 2)
    d.cubicTo(cx + w * 0.15, cy - h * 0.2, cx + w / 2, cy, cx + w / 2, cy + h * 0.18)
    d.arcTo(QRectF(cx - w / 2, cy - h * 0.14, w, w), 0, -180)
    d.cubicTo(cx - w / 2, cy, cx - w * 0.15, cy - h * 0.2, cx, cy - h / 2)
    return d


def _water(p: QPainter) -> None:
    _fill(p, _drop(-14, -14, 12), INK_DIM)
    _fill(p, _drop(14, -18, 10), INK_DIM)
    _fill(p, _drop(0, -2, 30))
    _pen(p, 1.6)
    for y in (18, 22, 26):
        wave = QPainterPath()
        x0 = -10
        wave.moveTo(x0, y)
        for k in range(4):
            wave.quadTo(x0 + k * 5 + 2.5, y - 2 if k % 2 == 0 else y + 2, x0 + (k + 1) * 5, y)
        p.drawPath(wave)


def _bug(p: QPainter) -> None:
    _pen(p, 2)
    for side in (-1, 1):
        for y, dy in ((-2, -6), (6, 0), (14, 7)):
            p.drawLine(QPointF(side * 8, y), QPointF(side * 18, y + dy))
        p.drawLine(QPointF(side * 3, -16), QPointF(side * 8, -22))
    head = QPainterPath()
    head.addEllipse(QRectF(-7, -18, 14, 11))
    _fill(p, head)
    body = QPainterPath()
    body.addEllipse(QRectF(-11, -10, 22, 30))
    _fill(p, body)
    _pen(p, 3, SCREEN_BOTTOM)
    p.drawLine(QPointF(0, -3), QPointF(0, 7))
    p.drawPoint(QPointF(0, 12.5))


def _spinner(p: QPainter) -> None:
    for i in range(12):
        a = math.radians(i * 30 - 90)
        c = QColor(INK)
        c.setAlphaF(0.18 + 0.82 * i / 11)
        _pen(p, 3.2, c)
        p.drawLine(QPointF(math.cos(a) * 9, math.sin(a) * 9), QPointF(math.cos(a) * 17, math.sin(a) * 17))


def _cracks(p: QPainter, centre: QPointF, screen: QRectF) -> None:
    rnd = _Lcg(7)
    c = QColor("#d6dde7")
    for i in range(14):
        a = math.radians(i * (360 / 14) + rnd.uniform(-9, 9))
        path = QPainterPath(centre)
        r, pt = 0.0, QPointF(centre)
        while r < 140:
            r += rnd.uniform(10, 22)
            a += math.radians(rnd.uniform(-14, 14))
            pt = QPointF(centre.x() + math.cos(a) * r, centre.y() + math.sin(a) * r)
            path.lineTo(pt)
        c.setAlphaF(0.55 + 0.4 * rnd.uniform(0, 1))
        _pen(p, 0.9 + rnd.uniform(0, 0.7), c)
        p.drawPath(path)
    # broken rings around the impact
    for radius in (7, 15, 26):
        c.setAlphaF(0.6)
        _pen(p, 0.9, c)
        start = rnd.uniform(0, 360)
        for k in range(5):
            p.drawArc(QRectF(centre.x() - radius, centre.y() - radius, radius * 2, radius * 2),
                      int((start + k * 72) * 16), int(rnd.uniform(25, 55) * 16))
    hole = QPainterPath()
    hole.addEllipse(centre, 3.5, 3.5)
    _fill(p, hole, QColor("#e8edf3"))


def _gear(p: QPainter) -> None:
    pts = []
    teeth = 8
    for i in range(teeth * 4):
        a = math.radians(i * 360 / (teeth * 4) - 90 + 360 / (teeth * 8))
        r = 17 if (i % 4) in (1, 2) else 12.5
        pts.append(QPointF(math.cos(a) * r, math.sin(a) * r - 6))
    gear = QPainterPath()
    gear.addPolygon(QPolygonF(pts))
    gear.closeSubpath()
    hole = QPainterPath()
    hole.addEllipse(QPointF(0, -6), 5.5, 5.5)
    _fill(p, gear.subtracted(hole))
    track = QPainterPath()
    track.addRoundedRect(QRectF(-22, 22, 44, 4), 2, 2)
    _fill(p, track, INK_DIM)
    done = QPainterPath()
    done.addRoundedRect(QRectF(-22, 22, 17, 4), 2, 2)
    _fill(p, done, QColor("#e6e9ef"))


def _terminal(p: QPainter) -> None:
    win = QPainterPath()
    win.addRoundedRect(QRectF(-23, -18, 46, 36), 5, 5)
    _fill(p, win)
    bar = QPainterPath()
    bar.addRect(QRectF(-23, -11, 46, 1.6))
    _fill(p, bar, SCREEN_BOTTOM)
    _pen(p, 2.6, SCREEN_BOTTOM)
    p.drawPolyline(QPolygonF([QPointF(-15, -3), QPointF(-8, 3), QPointF(-15, 9)]))
    p.drawLine(QPointF(-3, 10), QPointF(9, 10))
    f = QFont("Segoe UI", 8, QFont.Weight.Bold)
    p.setFont(f)
    p.setPen(SCREEN_BOTTOM)
    p.drawText(QRectF(4, -10, 16, 14), Qt.AlignmentFlag.AlignCenter, "#")


def _reset(p: QPainter) -> None:
    _pen(p, 4.2)
    p.drawArc(QRectF(-17, -17, 34, 34), 100 * 16, 290 * 16)
    # The arc ends at 100 + 290 = 390 = 30 degrees (Qt angles run counter-clockwise, screen y points down).
    a = math.radians(30)
    end = QPointF(17 * math.cos(a), -17 * math.sin(a))
    radial = QPointF(math.cos(a), -math.sin(a))
    tangent = QPointF(-math.sin(a), -math.cos(a))  # direction of travel at the end of the arc
    head = QPainterPath()
    head.moveTo(end + tangent * 9)
    head.lineTo(end + radial * 7)
    head.lineTo(end - radial * 7)
    head.closeSubpath()
    _fill(p, head)
    dot = QPainterPath()
    dot.addEllipse(QPointF(0, 0), 4, 4)
    _fill(p, dot)


def _sd_card(p: QPainter) -> None:
    card = QPainterPath()
    card.addPolygon(QPolygonF([QPointF(-15, -21), QPointF(7, -21), QPointF(15, -13), QPointF(15, 21),
                               QPointF(-15, 21)]))
    card.closeSubpath()
    _fill(p, card)
    for i in range(5):
        pin = QPainterPath()
        pin.addRoundedRect(QRectF(-11 + i * 5, -17, 3, 8), 1, 1)
        _fill(p, pin, SCREEN_BOTTOM)
    _pen(p, 3, SCREEN_BOTTOM)
    p.drawLine(QPointF(-6, 2), QPointF(6, 14))
    p.drawLine(QPointF(6, 2), QPointF(-6, 14))


def _pin(p: QPainter) -> None:
    pin = QPainterPath()
    pin.moveTo(0, 22)
    pin.cubicTo(-6, 10, -17, 2, -17, -7)
    pin.arcTo(QRectF(-17, -24, 34, 34), 180, -180)
    pin.cubicTo(17, 2, 6, 10, 0, 22)
    _fill(p, pin)
    f = QFont("Segoe UI", 13, QFont.Weight.Bold)
    p.setFont(f)
    p.setPen(SCREEN_BOTTOM)
    p.drawText(QRectF(-12, -20, 24, 26), Qt.AlignmentFlag.AlignCenter, "?")


def _padlock(p: QPainter) -> None:
    _pen(p, 4.5)
    p.drawArc(QRectF(-10, -22, 20, 22), 0, 180 * 16)
    p.drawLine(QPointF(-10, -11), QPointF(-10, -2))
    p.drawLine(QPointF(10, -11), QPointF(10, -2))
    body = QPainterPath()
    body.addRoundedRect(QRectF(-16, -3, 32, 25), 4, 4)
    _fill(p, body)
    hole = QPainterPath()
    hole.addEllipse(QPointF(0, 6), 3.5, 3.5)
    hole.addRect(QRectF(-1.5, 7, 3, 8))
    _fill(p, hole.simplified(), SCREEN_BOTTOM)


def _photo(p: QPainter) -> None:
    _pen(p, 3)
    p.drawRoundedRect(QRectF(-24, -18, 48, 36), 5, 5)
    p.drawPolyline(QPolygonF([QPointF(-20, 13), QPointF(-7, -2), QPointF(2, 7), QPointF(9, 0), QPointF(20, 12)]))
    p.drawEllipse(QPointF(10, -9), 3.5, 3.5)


def _folder(p: QPainter) -> None:
    path = QPainterPath(QPointF(-24, 17))
    for x, y in ((-24, -17), (-8, -17), (-3, -11), (24, -11), (24, 17)):
        path.lineTo(x, y)
    path.closeSubpath()
    _pen(p, 3)
    p.drawPath(path)
    p.drawLine(QPointF(0, -4), QPointF(0, 9))  # arrow: copy to the computer
    p.drawPolyline(QPolygonF([QPointF(-6, 4), QPointF(0, 10), QPointF(6, 4)]))


def _question(p: QPainter) -> None:
    p.setFont(QFont("Segoe UI", 22, QFont.Weight.Bold))
    p.setPen(INK)
    p.drawText(QRectF(-20, -20, 40, 40), Qt.AlignmentFlag.AlignCenter, "?")


GLYPHS: dict[str, Callable[[QPainter], None]] = {
    "photo": _photo,
    "folder": _folder,
    "accidental_deletion": _trash,
    "no_backup": _no_cloud,
    "water_damage": _water,
    "virus": _bug,
    "black_screen": _spinner,
    "os_crash": _gear,
    "rooted": _terminal,
    "factory_reset": _reset,
    "sd_card": _sd_card,
    "lost_stolen": _pin,
    "locked": _padlock,
}


class _Lcg:
    """Tiny deterministic generator so the cracked screen looks the same on every repaint."""

    def __init__(self, seed: int) -> None:
        self.s = seed

    def uniform(self, a: float, b: float) -> float:
        self.s = (self.s * 1103515245 + 12345) & 0x7FFFFFFF
        return a + (b - a) * self.s / 0x7FFFFFFF
