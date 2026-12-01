"""Nada se abre como ventana suelta: en Windows se veía un instante una «ventana doble».

Pasaba al llamar a show()/setVisible(True) sobre un widget que aún no tenía padre, y
también porque los modales eran ventanas aparte (ahora se dibujan dentro de la principal).
"""

import tempfile
from pathlib import Path

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QWidget

from alpekabot.bot import AlpekaBot
from alpekabot.config import AppConfig
from alpekabot.ui.log_panel import QtLogHandler
from alpekabot.ui.main_window import MainWindow


class _Spy(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.windows: list[str] = []

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt)
        if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow():
            self.windows.append(type(obj).__name__)
        return False


def test_arrancar_y_abrir_configuracion_solo_muestra_la_ventana_principal(qt_app):
    config = AppConfig()
    config.updates.beta = True  # la insignia «BETA ACTIVA» también se mostraba suelta
    spy = _Spy()
    QApplication.instance().installEventFilter(spy)
    try:
        window = MainWindow(AlpekaBot(config, db_path=Path(tempfile.mkdtemp()) / "t.db"), QtLogHandler())
        window.show()
        window.open_settings()
        assert not window._settings.isWindow()  # el modal va dentro de la ventana
        assert spy.windows == ["MainWindow"]
        window._settings.reject()
    finally:
        QApplication.instance().removeEventFilter(spy)
