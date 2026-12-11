"""Paginación común de las listas: de 10 en 10, con flechas y números.

Uso: ``rows = self._pager.slice(items, key=filtro)`` devuelve solo los de la página actual (y muestra u oculta la
barra). Si ``key`` cambia (otro texto del buscador) vuelve a la página 1; si no, se queda en la página en que estaba
(y retrocede sola si la última página se quedó vacía). ``changed`` avisa de que hay que repintar la lista.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from ..i18n import _
from . import theme as t
from .widgets import icon_button, label

PAGE_SIZE = 10
MAX_BUTTONS = 7  # con más páginas que esto se usan «…»


def page_slots(last: int, current: int) -> list[int | None]:
    """Páginas (desde 0) que muestran botón; ``None`` = «…». Siempre la primera, la última y las vecinas de la actual."""
    if last + 1 <= MAX_BUTTONS:
        return list(range(last + 1))
    shown = sorted({0, last, *(p for p in (current - 1, current, current + 1) if 0 <= p <= last)})
    slots: list[int | None] = []
    for page in shown:
        if slots and page - slots[-1] > 1:  # type: ignore[operator]
            slots.append(None)
        slots.append(page)
    return slots


class Pager(QWidget):
    changed = Signal()

    def __init__(self, size: int = PAGE_SIZE, parent=None) -> None:
        super().__init__(parent)
        self.size, self.page, self.total = size, 0, 0
        self._key: object = None
        self._info = label("", color=t.TEXT_3, size=11, mono=True)
        self._prev = icon_button("chevron-left", _("Previous page"), lambda: self.go(self.page - 1))
        self._next = icon_button("chevron-right", _("Next page"), lambda: self.go(self.page + 1))
        self._numbers = QHBoxLayout()
        self._numbers.setSpacing(4)
        self._numbers.setContentsMargins(0, 0, 0, 0)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self._info)
        lay.addStretch(1)
        lay.addWidget(self._prev)
        lay.addLayout(self._numbers)
        lay.addWidget(self._next)
        self.hide()

    @property
    def last_page(self) -> int:
        return max(0, (self.total - 1) // self.size)

    def slice(self, items: list, key: object = None) -> list:
        """Los elementos de la página actual; actualiza la barra."""
        if key != self._key:
            self._key, self.page = key, 0
        self.total = len(items)
        self.page = min(self.page, self.last_page)
        self._refresh()
        start = self.page * self.size
        return items[start:start + self.size]

    def start_index(self) -> int:
        """Posición (desde 0) del primer elemento de la página: sirve para numerar las filas."""
        return self.page * self.size

    def go(self, page: int) -> None:
        page = max(0, min(page, self.last_page))
        if page != self.page:
            self.page = page
            self.changed.emit()

    # --------------------------------------------------------------- dibujo
    def _refresh(self) -> None:
        show = self.total > self.size
        if self.parentWidget() is not None or not show:  # sin padre, mostrarlo abriría una ventana suelta en Windows
            self.setVisible(show)
        first = self.page * self.size + 1
        self._info.setText(_("{0}–{1} of {2}").format(first, min(self.total, first + self.size - 1), self.total))
        self._prev.setEnabled(self.page > 0)
        self._next.setEnabled(self.page < self.last_page)
        while self._numbers.count():
            item = self._numbers.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        for slot in page_slots(self.last_page, self.page):
            if slot is None:
                self._numbers.addWidget(label("…", color=t.TEXT_3, size=12))
                continue
            b = QPushButton(str(slot + 1))
            b.setCursor(self._prev.cursor())
            b.setFixedSize(30, 28)
            on = slot == self.page
            b.setStyleSheet(
                f"QPushButton {{ background: {t.ACCENT if on else 'transparent'}; color: {'#ffffff' if on else t.TEXT_2};"
                f" border: 1px solid {t.ACCENT if on else t.BORDER}; border-radius: 8px; font-size: 12px; padding: 0; }}"
                f"QPushButton:hover {{ border-color: {t.ACCENT}; }}")
            b.clicked.connect(lambda _checked=False, p=slot: self.go(p))
            self._numbers.addWidget(b)
