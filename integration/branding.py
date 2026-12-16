"""Mix Translation IME brand artwork (Icon A: Jade Glass Prism) and ICO builder.

Renders crisp anti-aliased multi-DPI icons using Qt vector primitives so every
window, tray state, shortcut, and Win32 branding DLL shares one cohesive mark.
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import struct

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

ICO_SIZES = (16, 24, 32, 48, 64, 256)
# PIME requests LoadImageW(..., 0, 0, LR_LOADFROMFILE), which takes the
# first ICO frame. Supply a high-resolution source for scaled taskbars.
MODE_SIZES = (64, 16, 20, 24, 28, 32, 40, 48, 96, 128, 256)


def _squircle_path(rect: QRectF, radius_ratio: float = 0.24) -> QPainterPath:
    """Superellipse-inspired rounded square matching Windows 11 / macOS Fluent icons."""
    path = QPainterPath()
    r = min(rect.width(), rect.height()) * radius_ratio
    path.addRoundedRect(rect, r, r)
    return path


def render_icon_image(size: int, *, status: str | None = None, mode: str | None = None,
                      full: bool = False, caps: bool = False) -> QImage:
    """Render the Mix 'M' or one of PIME's input mode indicators.

    status: None (default), 'capturing' (emerald live dot), 'paused' (amber dot),
            or 'error' (coral dot).
    mode: None (brand mark), 'chi' (中) or 'eng' (EN).
    """
    if mode not in (None, "chi", "eng"):
        raise ValueError("Unknown input mode")
    # Super-sample small icons for razor-sharp edges down to 16x16.
    scale = 4 if size <= 64 else 2
    canvas = size * scale
    img = QImage(canvas, canvas, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    # Coordinate system normalized to 0..100 for resolution-independent precision.
    p.scale(canvas / 100.0, canvas / 100.0)

    # 1. Outer squircle backdrop: deep obsidian-to-emerald-teal gradient.
    outer = QRectF(5.0, 5.0, 90.0, 90.0)
    bg_path = _squircle_path(outer, 0.25)

    bg_grad = QLinearGradient(8.0, 6.0, 92.0, 94.0)
    bg_grad.setColorAt(0.0, QColor("#0B1620"))
    bg_grad.setColorAt(0.52, QColor("#0F232C"))
    bg_grad.setColorAt(1.0, QColor("#0A2B2A"))
    p.fillPath(bg_path, bg_grad)

    # Subtle ambient internal glow behind the symbol.
    p.save()
    p.setClipPath(bg_path)
    glow_left = QRadialGradient(34.0, 56.0, 44.0)
    glow_left.setColorAt(0.0, QColor(45, 212, 191, 68))
    glow_left.setColorAt(1.0, QColor(45, 212, 191, 0))
    p.fillRect(outer, glow_left)

    glow_right = QRadialGradient(70.0, 46.0, 44.0)
    glow_right.setColorAt(0.0, QColor(56, 189, 248, 62))
    glow_right.setColorAt(1.0, QColor(56, 189, 248, 0))
    p.fillRect(outer, glow_right)

    # Subtle top-left diagonal glass sheen across the tile.
    sheen = QPainterPath()
    sheen.moveTo(5.0, 5.0)
    sheen.lineTo(74.0, 5.0)
    sheen.quadTo(44.0, 38.0, 5.0, 56.0)
    sheen.closeSubpath()
    sheen_grad = QLinearGradient(10.0, 6.0, 50.0, 48.0)
    sheen_grad.setColorAt(0.0, QColor(255, 255, 255, 26))
    sheen_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillPath(sheen, sheen_grad)
    p.restore()

    # 2. Inner hairline rim light (Windows 11 glass depth).
    rim_rect = QRectF(6.2, 6.2, 87.6, 87.6)
    rim_grad = QLinearGradient(10.0, 6.0, 90.0, 94.0)
    rim_grad.setColorAt(0.0, QColor(148, 242, 232, 115))
    rim_grad.setColorAt(0.5, QColor(255, 255, 255, 34))
    rim_grad.setColorAt(1.0, QColor(56, 189, 248, 95))
    p.setPen(QPen(rim_grad, 2.2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(_squircle_path(rim_rect, 0.245))

    if mode is None:
        _paint_mark(p, size)
    else:
        _paint_mode(p, size, mode, full, caps)

    # Optional live tray status badge in bottom-right corner.
    if status in ("capturing", "paused", "error"):
        dot_colors = {
            "capturing": QColor("#22C55E"),
            "paused": QColor("#F59E0B"),
            "error": QColor("#F43F5E"),
        }
        center = QPointF(81.0, 81.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0B1620"))
        p.drawEllipse(center, 17.5, 17.5)
        p.setBrush(dot_colors[status])
        p.drawEllipse(center, 12.0, 12.0)

    p.end()
    return img.scaled(
        size,
        size,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _paint_mark(p: QPainter, size: int) -> None:
    # 3. Sculptural frosted-glass "M" formed by two symmetrical overlapping ribbons.
    # Use thicker stroke at 16-24px so the silhouette stays razor-sharp in the tray.
    stroke = 13.8 if size <= 24 else 11.4

    # Soft shadow beneath the M ribbons for floating glass depth.
    if size >= 32:
        shadow_path = QPainterPath()
        shadow_path.moveTo(25.0, 74.0)
        shadow_path.lineTo(25.0, 32.0)
        shadow_path.quadTo(25.0, 26.5, 31.0, 31.0)
        shadow_path.lineTo(50.0, 56.5)
        shadow_path.lineTo(69.0, 31.0)
        shadow_path.quadTo(75.0, 26.5, 75.0, 32.0)
        shadow_path.lineTo(75.0, 74.0)
        p.setPen(QPen(QColor(0, 0, 0, 78), stroke + 3.0, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(shadow_path)

    # Ribbon 1 (Left vertical stem -> upper-left bend -> descending diagonal to center V): Luminous Mint-Jade.
    left_ribbon = QPainterPath()
    left_ribbon.moveTo(25.0, 73.0)
    left_ribbon.lineTo(25.0, 33.0)
    left_ribbon.cubicTo(25.0, 25.5, 32.5, 24.5, 36.8, 30.8)
    left_ribbon.lineTo(50.0, 54.0)

    jade_grad = QLinearGradient(22.0, 24.0, 52.0, 74.0)
    jade_grad.setColorAt(0.0, QColor("#7CFCEB"))
    jade_grad.setColorAt(0.42, QColor("#2DD4BF"))
    jade_grad.setColorAt(1.0, QColor("#0D9488"))
    jade_pen = QPen(jade_grad, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(jade_pen)
    p.drawPath(left_ribbon)

    # Ribbon 2 (Center V -> ascending diagonal -> upper-right bend -> right vertical stem): Frosted Sky-Azure.
    right_ribbon = QPainterPath()
    right_ribbon.moveTo(50.0, 54.0)
    right_ribbon.lineTo(63.2, 30.8)
    right_ribbon.cubicTo(67.5, 24.5, 75.0, 25.5, 75.0, 33.0)
    right_ribbon.lineTo(75.0, 73.0)

    azure_grad = QLinearGradient(48.0, 56.0, 78.0, 28.0)
    azure_grad.setColorAt(0.0, QColor(125, 232, 255, 236))
    azure_grad.setColorAt(0.45, QColor(56, 189, 248, 240))
    azure_grad.setColorAt(1.0, QColor(37, 136, 235, 248))
    azure_pen = QPen(azure_grad, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(azure_pen)
    p.drawPath(right_ribbon)

    # Frosted glass refraction glow right at the central V-fold intersection.
    v_glow = QRadialGradient(50.0, 53.5, 11.5)
    v_glow.setColorAt(0.0, QColor(235, 255, 255, 200))
    v_glow.setColorAt(0.55, QColor(125, 242, 248, 120))
    v_glow.setColorAt(1.0, QColor(56, 189, 248, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(v_glow)
    p.drawEllipse(QPointF(50.0, 53.5), 11.5, 11.5)

    # Crisp glass inner edge highlights along both crests at medium/large sizes.
    if size >= 32:
        spec_l = QPainterPath()
        spec_l.moveTo(23.2, 42.0)
        spec_l.lineTo(23.2, 33.2)
        spec_l.cubicTo(23.2, 27.0, 29.8, 25.8, 33.8, 30.8)
        p.setPen(QPen(QColor(255, 255, 255, 105), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(spec_l)

        spec_r = QPainterPath()
        spec_r.moveTo(66.2, 30.8)
        spec_r.cubicTo(70.2, 25.8, 76.8, 27.0, 76.8, 33.2)
        spec_r.lineTo(76.8, 42.0)
        p.setPen(QPen(QColor(255, 255, 255, 95), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(spec_r)


def _paint_mode(p: QPainter, size: int, mode: str, full: bool, caps: bool) -> None:
    """Hand-drawn strokes keep the indicators legible without a font dependency."""
    p.save()
    if full:
        p.translate(0, 3)
        p.scale(1, 0.86)
    glyph = QPainterPath()
    if mode == "chi":
        glyph.addRect(QRectF(24, 33, 52, 29))
        glyph.moveTo(50, 21)
        glyph.lineTo(50, 79)
        width = 11 if size <= 24 else 9.5
    else:
        glyph.moveTo(42, 29)
        glyph.lineTo(21, 29)
        glyph.lineTo(21, 71)
        glyph.lineTo(42, 71)
        glyph.moveTo(21, 50)
        glyph.lineTo(39, 50)
        glyph.moveTo(57, 71)
        glyph.lineTo(57, 29)
        glyph.lineTo(79, 71)
        glyph.lineTo(79, 29)
        width = 9 if size <= 24 else 8
    ink = QLinearGradient(20, 25, 82, 75)
    ink.setColorAt(0, QColor("#7CFCEB"))
    ink.setColorAt(0.42, QColor("#2DD4BF"))
    ink.setColorAt(0.64, QColor("#7DE8FF"))
    ink.setColorAt(1, QColor("#38BDF8"))
    p.setPen(QPen(ink, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawPath(glyph)
    p.restore()
    if full:
        p.setPen(QPen(QColor("#7DE8FF"), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(32, 83), QPointF(68, 83))
    if caps:
        p.setPen(QPen(QColor("#0B1620"), 3))
        p.setBrush(QColor("#FBBF24"))
        p.drawEllipse(QPointF(82, 16), 9, 9)


def app_icon(*, status: str | None = None) -> QIcon:
    """Return a multi-DPI QIcon suitable for windows, taskbar, and system tray."""
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(QPixmap.fromImage(render_icon_image(sz, status=status)))
    return icon


def _png_bytes(image: QImage) -> bytes:
    buf = QByteArray()
    io = QBuffer(buf)
    io.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(io, "PNG")
    io.close()
    return bytes(buf)


def build_ico(destination: Path, sizes: tuple[int, ...] = ICO_SIZES, *, mode: str | None = None,
              full: bool = False, caps: bool = False) -> Path:
    """Write a standard multi-resolution Windows ICO containing PNG frames."""
    frames = [(sz, _png_bytes(render_icon_image(sz, mode=mode, full=full, caps=caps))) for sz in sizes]
    out = BytesIO()
    # ICONDIR header: reserved=0, type=1 (ICO), count=len(frames)
    out.write(struct.pack("<HHH", 0, 1, len(frames)))
    offset = 6 + 16 * len(frames)
    for sz, data in frames:
        dim = 0 if sz >= 256 else sz
        out.write(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    for _, data in frames:
        out.write(data)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(out.getvalue())
    return destination


def main():
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication([])
    target = Path(__file__).resolve().parents[1] / "interaction/ime/pime/icon.ico"
    build_ico(target)
    print("Generated Mix Icon A:", target, target.stat().st_size, "bytes")
    for lang in ("chi", "eng"):
        for shape in ("half", "full"):
            for caps in ("off", "on"):
                path = target.with_name(f"mode_{lang}_{shape}_caps{caps}.ico")
                build_ico(path, MODE_SIZES, mode=lang, full=shape == "full", caps=caps == "on")
                print("Generated Mix mode icon:", path)


if __name__ == "__main__":
    main()
