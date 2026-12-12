"""Pantalla de carga: logo, versión y en qué paso va el arranque.

Se muestra nada más crear ``QApplication``, ANTES de importar lo pesado (aiohttp,
twitchAPI…) y de construir la ventana, y se cierra en cuanto la ventana principal se
pinta. Solo usa PySide6 y el tema, para aparecer lo antes posible.
"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QEventLoop, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from ..i18n import _
from .. import APP_NAME, __version__
from . import theme as t

_DWMWA_TRANSITIONS_FORCEDISABLED = 3
CREDITS = "Producciones Alpeka/LonyArts"  # nombre propio: no se traduce


class Splash(QWidget):
    WIDTH, HEIGHT, RADIUS, LOGO = 380, 280, 14, 72

    def __init__(self) -> None:
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setWindowTitle(APP_NAME)
        self._text = _("Starting…")
        self._value = 0.0
        ratio = self.devicePixelRatioF()
        size = round(self.LOGO * ratio)
        self._logo = QPixmap(str(t.ASSETS / "app.png")).scaled(size, size, Qt.KeepAspectRatio,
                                                                Qt.SmoothTransformation)
        self._logo.setDevicePixelRatio(ratio)
        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.move(area.center().x() - self.WIDTH // 2, area.center().y() - self.HEIGHT // 2)

    def start(self) -> None:
        """Se muestra sin la animación de apertura de Windows (que parecía una ventana doble)."""
        if sys.platform == "win32":
            try:
                off = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    ctypes.c_void_p(int(self.winId())), _DWMWA_TRANSITIONS_FORCEDISABLED,
                    ctypes.byref(off), ctypes.sizeof(off))
            except Exception:  # noqa: BLE001 (un adorno: nunca debe impedir arrancar)
                pass
        self.show()
        self._flush()

    def step(self, text: str, value: float) -> None:
        """Cambia el texto de estado y la barra (0 a 1) y lo pinta al momento."""
        self._text = text
        self._value = max(0.0, min(1.0, value))
        self._flush()

    def _flush(self) -> None:
        # Durante el arranque no corre ningún bucle de eventos: se pinta a mano
        self.repaint()
        QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)

    @property
    def text(self) -> str:
        return self._text

    @property
    def value(self) -> float:
        return self._value

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()

        card = QPainterPath()
        card.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), self.RADIUS, self.RADIUS)
        p.fillPath(card, QColor(t.BG_850))
        p.setPen(QPen(QColor(t.BORDER), 1))
        p.drawPath(card)

        p.drawPixmap((w - self.LOGO) // 2, 34, self._logo)

        p.setPen(QColor(t.TEXT))
        p.setFont(t.font(20, QFont.Bold))
        p.drawText(QRectF(0, 116, w, 30), Qt.AlignCenter, APP_NAME)
        p.setPen(QColor(t.TEXT_3))
        p.setFont(t.font(11, mono=True))
        p.drawText(QRectF(0, 146, w, 18), Qt.AlignCenter, f"v{__version__}")
        p.setFont(t.font(11))
        p.drawText(QRectF(0, 168, w, 18), Qt.AlignCenter, CREDITS)

        p.setPen(QColor(t.TEXT_2))
        p.setFont(t.font(12))
        p.drawText(QRectF(0, 212, w, 20), Qt.AlignCenter, self._text)

        bar = QRectF((w - 220) / 2, 242, 220, 4)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t.BG_600))
        p.drawRoundedRect(bar, 2, 2)
        if self._value > 0:
            p.setBrush(QColor(t.ACCENT))
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), bar.width() * self._value, bar.height()), 2, 2)
