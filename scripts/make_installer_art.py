"""Genera las imágenes del instalador (installer/art/*.bmp) a partir de la mascota.

    python scripts/make_installer_art.py

Usa installer/art/portrait.png (barra lateral) y installer/art/face.png (logo pequeño).
Inno Setup elige la medida más cercana a la escala de pantalla del usuario, por eso hay varias de cada una.
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ART = ROOT / "installer" / "art"
FONTS = ROOT / "alpekabot" / "assets" / "fonts"
ACCENT, TEXT, DIM = QColor("#9146ff"), QColor("#f2f3f7"), QColor("#a99fc4")
CREDITS = "Producciones Alpeka/LonyArts"      # el mismo texto del pie de la app (main_window.FOOTER_TEXT)
LARGE = [(164, 314), (246, 459), (328, 628)]   # barra lateral de bienvenida y final
SMALL = [55, 64, 80, 110]                       # logo arriba a la derecha en las demás pantallas


def font(file: str, px: float) -> QFont:
    family = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(FONTS / file)))[0]
    f = QFont(family)
    f.setPixelSize(round(px))
    return f


def save(image: QImage, name: str) -> None:
    image.convertToFormat(QImage.Format_RGB888).save(str(ART / name), "BMP")  # Inno Setup pide 24 bits


def large(portrait: QImage, w: int, h: int) -> QImage:
    s = w / 164
    bg = portrait.pixelColor(portrait.width() // 2, portrait.height() - 1)   # el fondo de abajo, sin costura
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(bg)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
    ph = w * portrait.height() / portrait.width()
    p.drawImage(QRectF(0, 0, w, ph), portrait)
    calm = QLinearGradient(0, ph * 0.62, 0, ph * 0.80)  # apaga los adornos de abajo: ahí va el texto
    calm.setColorAt(0, QColor(bg.red(), bg.green(), bg.blue(), 0))
    calm.setColorAt(1, QColor(bg.red(), bg.green(), bg.blue(), 235))
    p.fillRect(QRectF(0, ph * 0.62, w, h), calm)
    top = ph * 0.80
    p.setPen(TEXT)
    p.setFont(font("Inter-700.ttf", 23 * s))
    p.drawText(QRectF(0, top, w, 32 * s), Qt.AlignCenter, "AlpekaBOT")
    p.fillRect(QRectF(w / 2 - 16 * s, top + 36 * s, 32 * s, 3 * s), ACCENT)
    p.setPen(DIM)
    p.setFont(font("JetBrainsMono-500.ttf", 8.5 * s))
    for i, line in enumerate(("Twitch + Kick", "Canciones · TTS", "Asistente de voz")):
        p.drawText(QRectF(0, top + 46 * s + i * 14 * s, w, 14 * s), Qt.AlignCenter, line)
    p.setPen(QColor(DIM.red(), DIM.green(), DIM.blue(), 170))
    p.setFont(font("Inter-500.ttf", 7.5 * s))
    p.drawText(QRectF(0, h - 22 * s, w, 14 * s), Qt.AlignCenter, CREDITS)
    p.end()
    return img


def small(face: QImage, size: int) -> QImage:
    img = QImage(size, size, QImage.Format_RGB32)
    img.fill(QColor("#090a0d"))                       # esquinas redondeadas sobre el fondo oscuro del instalador
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, size, size), size * 0.22, size * 0.22)
    p.setClipPath(clip)
    p.drawImage(QRectF(0, 0, size, size), face)
    p.end()
    return img


def main() -> None:
    app = QGuiApplication([])  # noqa: F841 (las fuentes lo necesitan)
    portrait, face = QImage(str(ART / "portrait.png")), QImage(str(ART / "face.png"))
    if portrait.isNull() or face.isNull():
        raise SystemExit("Faltan installer/art/portrait.png o face.png")
    for w, h in LARGE:
        save(large(portrait, w, h), f"wizard-{w}x{h}.bmp")
    for size in SMALL:
        save(small(face, size), f"wizard-small-{size}.bmp")
    print("Imágenes del instalador generadas en", ART)


if __name__ == "__main__":
    main()
