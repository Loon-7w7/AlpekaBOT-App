"""Cerrar a la bandeja: la ventana se oculta y solo «Salir» cierra de verdad."""
import asyncio
import tempfile
from pathlib import Path

from alpekabot.bot import AlpekaBot
from alpekabot.config import AppConfig
from alpekabot.ui.log_panel import QtLogHandler
from alpekabot.ui.main_window import MainWindow


def _window(qt_app) -> MainWindow:
    asyncio.set_event_loop(asyncio.new_event_loop())
    return MainWindow(AlpekaBot(AppConfig(), db_path=Path(tempfile.mkdtemp()) / "t.db"), QtLogHandler())


def test_cerrar_oculta_con_bandeja(qt_app, monkeypatch):
    win = _window(qt_app)
    win.bot.config.ui.close_to_tray = True
    monkeypatch.setattr(win._tray, "isVisible", lambda: True)
    win.show()
    win.close()
    assert win.isHidden() and not win._closing


def test_salir_pide_cierre_de_verdad(qt_app, monkeypatch):
    win = _window(qt_app)
    monkeypatch.setattr(win, "close", lambda: None)
    win.quit_app()
    assert win._quit_requested
