"""Exportar e importar comandos y ajustes: un modal con dos modos y casillas por categoría."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFileDialog, QLabel, QLayout, QMessageBox, QWidget

from ..features import backup
from ..i18n import _
from . import theme as t
from .widgets import ChipGroup, ModalDialog, button, frame, hbox, label, vbox

log = logging.getLogger(__name__)


class BackupDialog(ModalDialog):
    def __init__(self, bot, on_restart, parent=None) -> None:
        super().__init__(_("Export and import"),
                         _("Save your commands and settings in a file, or load them from a file."),
                         "download", parent, width=680)
        self._bot = bot
        self._content: dict | None = None  # el archivo elegido para importar

        self._mode = ChipGroup([(_("Export"), "export", None), (_("Import"), "import", None)])
        self.body.addWidget(self._mode)

        # ---- exportar
        self._out_boxes = self._boxes(True)
        self._out_msg = self._message()
        self._export_page = self._page(
            label(_("The file never has passwords, Discord links, the YouTube key or your accounts."),
                  color=t.TEXT_3, size=11, wrap=True),
            self._card(self._out_boxes),
            hbox(button(_("Export…"), "download", "primary", self._export), None),
            self._out_msg)

        # ---- importar
        self._in_boxes = self._boxes(False)
        self._in_msg = self._message()
        self._file_label = label(_("No file chosen"), color=t.TEXT_3, size=12)
        self._how = ChipGroup([(_("Add and update"), "merge", None), (_("Replace"), "replace", None)])
        self._how.set_value("merge")
        self._import_btn = button(_("Import"), "check", "primary", self._import)
        self._import_btn.setEnabled(False)
        self._restart_btn = button(_("Restart now"), slot=on_restart)
        self._restart_btn.hide()
        self._import_page = self._page(
            hbox(button(_("Choose file…"), "download", slot=self._choose), self._file_label, None, spacing=12),
            self._card(self._in_boxes),
            self._how,
            label(_("Add and update keeps what you have and changes what has the same name. Replace first "
                    "deletes what you have in each chosen part."), color=t.TEXT_3, size=11, wrap=True),
            hbox(self._import_btn, self._restart_btn, None),
            self._in_msg)

        self.body.addWidget(self._export_page)
        self.body.addWidget(self._import_page)
        self._import_page.hide()
        self._mode.changed.connect(lambda mode: (self._export_page.setVisible(mode == "export"),
                                                 self._import_page.setVisible(mode == "import")))
        self._mode.set_value("export")
        self.footer.addStretch(1)
        self.footer.addWidget(button(_("Close"), slot=self.reject))

    # ------------------------------------------------------------- piezas
    @staticmethod
    def _message() -> QLabel:
        msg = label("", size=12, wrap=True)
        msg.setTextFormat(Qt.PlainText)  # puede llevar nombres del archivo: nunca como HTML
        return msg

    @staticmethod
    def _boxes(on: bool) -> dict[str, QCheckBox]:
        boxes = {}
        for key, name in backup.CATEGORIES:
            box = QCheckBox(name)
            box.setChecked(on)
            box.setEnabled(on)  # al importar se activan solo las que trae el archivo
            boxes[key] = box
        return boxes

    @staticmethod
    def _card(boxes: dict[str, QCheckBox]) -> QWidget:
        return frame("cardInner", vbox(*boxes.values(), spacing=8, margins=(16, 12, 16, 12)))

    @staticmethod
    def _page(*items) -> QWidget:
        page = QWidget()
        lay = vbox(spacing=10)
        for item in items:
            lay.addLayout(item) if isinstance(item, QLayout) else lay.addWidget(item)
        page.setLayout(lay)
        return page

    @staticmethod
    def _show(msg: QLabel, text: str, ok: bool) -> None:
        msg.setStyleSheet(f"color: {t.GREEN if ok else t.RED}; font-size: 12px;")
        msg.setText(text)

    @staticmethod
    def _chosen(boxes: dict[str, QCheckBox]) -> list[str]:
        return [key for key, box in boxes.items() if box.isEnabled() and box.isChecked()]

    # ------------------------------------------------------------ exportar
    def _export(self) -> None:
        keys = self._chosen(self._out_boxes)
        if not keys:
            self._show(self._out_msg, _("Choose at least one part."), False)
            return
        path, _filter = QFileDialog.getSaveFileName(
            self, _("Save backup"), str(Path.home() / f"AlpekaBOT-{date.today():%Y-%m-%d}.json"),
            _("AlpekaBOT backup (*.json)"))
        if not path:
            return
        try:
            backup.write_file(path, backup.export_data(self._bot, keys))
        except OSError:
            self._show(self._out_msg, _("The file could not be saved there."), False)
            return
        self._show(self._out_msg, _("Saved: {0}").format(path), True)

    # ------------------------------------------------------------ importar
    def _choose(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, _("Choose a backup"), str(Path.home()),
                                                    _("AlpekaBOT backup (*.json)"))
        if not path:
            return
        try:
            content = backup.read_file(path)
        except ValueError as exc:
            self._content = None
            self._import_btn.setEnabled(False)
            self._show(self._in_msg, str(exc), False)
            return
        self._content = content
        self._file_label.setText(Path(path).name)
        present = backup.available(content)
        for key, box in self._in_boxes.items():
            box.setEnabled(key in present)
            box.setChecked(key in present)
        self._import_btn.setEnabled(bool(present))
        self._show(self._in_msg, "" if present else _("This backup has nothing to import."), not present)

    def _import(self) -> None:
        keys = self._chosen(self._in_boxes)
        if self._content is None or not keys:
            self._show(self._in_msg, _("Choose at least one part."), False)
            return
        replace_all = self._how.value() == "replace"
        if replace_all and QMessageBox.question(
                self, _("Replace"), _("This deletes what you have now in each chosen part. Continue?")
        ) != QMessageBox.Yes:
            return
        try:
            lines = backup.import_data(self._bot, self._content, keys, replace_all)
        except Exception:  # noqa: BLE001 - el archivo puede traer cualquier cosa; no cerrar la app por eso
            log.exception("No se pudo importar el respaldo")
            self._show(self._in_msg, _("The import failed. See the console for details."), False)
            return
        self._show(self._in_msg, "\n".join(lines + [_("Restart AlpekaBOT to see all the changes.")]), True)
        self._restart_btn.show()
