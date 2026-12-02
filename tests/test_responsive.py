"""La ventana se adapta desde 1440 px hasta el mínimo de 800 px: nada fuerza un ancho mayor."""

import asyncio
import tempfile
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QScrollArea

from alpekabot.bot import AlpekaBot
from alpekabot.config import AppConfig
from alpekabot.ui.log_panel import QtLogHandler
from alpekabot.ui.main_window import MIN_HEIGHT, MIN_WIDTH, MainWindow
from alpekabot.ui.shell import COMPACT_W, FULL_W
from alpekabot.ui.theme import apply_dark_theme


def _window() -> MainWindow:
    return MainWindow(AlpekaBot(AppConfig(), db_path=Path(tempfile.mkdtemp()) / "t.db"), QtLogHandler())


@pytest.fixture(scope="module")
def win(qt_app):
    """Los anchos dependen de las fuentes y los estilos de la app: se miden con el tema puesto."""
    font, palette, style = qt_app.font(), qt_app.palette(), qt_app.styleSheet()
    apply_dark_theme(qt_app)
    loop = asyncio.new_event_loop()  # algunas páginas lanzan tareas al mostrarse y otros tests dejan el bucle sin definir
    asyncio.set_event_loop(loop)
    window = _window()  # construirla cuesta unos segundos: una sola para todos los tests
    window.show()
    yield window
    window.hide()
    loop.close()
    qt_app.setFont(font)
    qt_app.setPalette(palette)
    qt_app.setStyleSheet(style)


def _settle() -> None:
    QApplication.processEvents()
    QApplication.processEvents()


def test_el_minimo_de_la_ventana_es_800(win):
    assert (win.minimumWidth(), win.minimumHeight()) == (800, 560) == (MIN_WIDTH, MIN_HEIGHT)
    win.resize(300, 300)  # no puede bajar del mínimo
    _settle()
    assert win.width() == MIN_WIDTH and win.height() == MIN_HEIGHT


def test_a_800_px_la_barra_lateral_se_compacta_y_ninguna_pagina_pide_mas_ancho(win):
    win.resize(MIN_WIDTH, MIN_HEIGHT)
    _settle()
    assert win.sidebar.compact and win.sidebar.width() == COMPACT_W
    available = win.width() - COMPACT_W
    for key, (page, *_rest) in win._pages.items():
        win.show_page(key)
        _settle()
        needs = [page.minimumSizeHint().width()]
        needs += [sa.widget().minimumSizeHint().width() for sa in page.findChildren(QScrollArea)
                  if sa.widget() is not None and sa.isVisible()]
        assert max(needs) <= available, f"{key} pide {max(needs)} px y solo hay {available}"
    assert win.now_bar.minimumSizeHint().width() <= available
    assert win._header.minimumSizeHint().width() <= available


def test_en_ancho_la_barra_lateral_vuelve_a_ser_completa(win):
    win.resize(MIN_WIDTH, MIN_HEIGHT)
    _settle()
    win.resize(1440, 900)
    _settle()
    assert not win.sidebar.compact and win.sidebar.width() == FULL_W


def test_el_texto_recortado_no_cambia_el_tamano_que_pide(qt_app):
    """Si al recortarse pidiera menos ancho, el layout le daría otro y entraría en bucle (parpadeo)."""
    from PySide6.QtWidgets import QHBoxLayout, QWidget

    from alpekabot.ui.commands_tab import ElidedLabel
    from alpekabot.ui.widgets import FlexWidth

    row = QWidget()
    left, text = FlexWidth(230), ElidedLabel("¡Hola $user! Llevamos $uptime en directo. " * 3)
    lay = QHBoxLayout(row)
    lay.addWidget(left, 1)
    lay.addWidget(text, 2)
    row.resize(1200, 60)
    row.show()
    _settle()
    hint = text.sizeHint()
    widths = []
    for w in (700, 520, 400):
        row.resize(w, 60)
        _settle()
        widths.append(text.width())
        _settle()  # una segunda vuelta no debe moverlo: ya está estable
        assert text.width() == widths[-1]
    assert text.sizeHint() == hint
    assert text.text() != text.toolTip()  # sí se recortó
    row.hide()
