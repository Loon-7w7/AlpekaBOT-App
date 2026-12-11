"""Página «Timers»: tarjetas de mensajes automáticos y modal para crear/editar."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFrame, QLineEdit, QMessageBox, QPlainTextEdit, QSlider, QSpinBox, QWidget

from ..features.timers import Timer, TimerRepository
from ..i18n import _
from . import theme as t
from .pager import Pager
from .commands_tab import ElidedLabel, VariablesBar, clip_label, platform_line, scroll_page
from .widgets import (
    StatLine,
    ModalDialog,
    PlatformPicker,
    FlexWidth,
    Toggle,
    button,
    clear_layout,
    frame,
    hbox,
    icon_button,
    icon_label,
    label,
    section_header,
    vbox,
)

TIMER_VARIABLES = ["$channel", "$platform", "$uptime", "$game", "$title", "$random(1,100)", "$pick(a|b|c)"]


class TimerRow(QFrame):
    def __init__(self, page: "TimersTab", timer: Timer) -> None:
        super().__init__()
        self.setObjectName("row")
        color = t.TEXT if timer.enabled else t.TEXT_3
        left = FlexWidth(230)
        left.setLayout(vbox(hbox(icon_label("clock", t.ACCENT_SOFT if timer.enabled else t.TEXT_4, 15),
                                 label(timer.name, size=15, bold=True, color=color), None, spacing=8),
                            platform_line(timer.platforms), spacing=6))
        message = ElidedLabel(timer.message)
        message.setStyleSheet(f"font-size: 14px; color: {color};")
        meta = label(_("Every <b style='color:{0}'>{1} min</b> &nbsp;·&nbsp; at least {2} messages in the chat &nbsp;·&nbsp; only while live").format(t.TEXT_2, timer.interval_min, timer.min_lines),
                     color=t.TEXT_3, size=11, mono=True)
        clip_label(meta)
        middle = QWidget()
        middle.setLayout(vbox(message, meta, spacing=6))
        toggle = Toggle(timer.enabled)
        toggle.setToolTip(_("Turn on / pause"))
        toggle.toggled.connect(lambda on: page.repo.update(replace(timer, enabled=on)))
        edit = icon_button("pencil", _("Edit"), lambda: page.open_dialog(timer), t.TEXT_2, 17)
        lay = hbox(left, middle, toggle, 6, edit, spacing=12, margins=(18, 14, 14, 14))
        lay.setStretchFactor(left, 1)
        lay.setStretchFactor(middle, 2)
        self.setLayout(lay)


class TimersTab(QWidget):
    title = _("Timers (automatic messages)")
    icon = "clock"

    def __init__(self, repo: TimerRepository, bus, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.repo = repo
        self._timers: list[Timer] = []

        new = button(_("New timer"), "plus", "primary", lambda: self.open_dialog(None))
        self.actions = QWidget()
        self.actions.setLayout(hbox(new, spacing=10))

        self._stats = StatLine()
        info = label(_("They are sent only while live, when the time has passed <b>and</b> other people have written that many messages since the last one. At most one per platform each time."),
                     color=t.TEXT_3, size=12, wrap=True)
        head, self._count = section_header("clock", _("Automatic messages"))
        self._list = vbox(spacing=10)
        self._empty = label(_("No timers yet. Create one with “New timer”."), color=t.TEXT_3, size=13)
        self._pager = Pager()
        self._pager.changed.connect(self.reload)
        content = vbox(hbox(info, 20, self._stats), VariablesBar(TIMER_VARIABLES), 6, head, self._list,
                       self._empty, self._pager, None, spacing=14, margins=(28, 20, 28, 24))
        self.setLayout(vbox(scroll_page(content), spacing=0))

        bus.timers_changed.connect(self.reload)
        self.reload()

    @property
    def any_enabled(self) -> bool:
        return any(x.enabled for x in self._timers)

    def reload(self) -> None:
        self._timers = self.repo.list_all()
        active = sum(1 for x in self._timers if x.enabled)
        self._stats.set([(t.GREEN, _("{0} On").format(active)), (t.AMBER, _("{0} Paused").format(len(self._timers) - active))])
        self._count.setText(f"{len(self._timers)} timers")
        clear_layout(self._list)
        for x in self._pager.slice(self._timers):
            self._list.addWidget(TimerRow(self, x))
        self._empty.setVisible(not self._timers)

    def open_dialog(self, timer: Timer | None) -> None:
        # open() y no exec(): exec() crea un bucle anidado que frena las tareas asyncio (qasync)
        dlg = TimerDialog(self.repo, timer, self)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.open()


class TimerDialog(ModalDialog):
    def __init__(self, repo: TimerRepository, timer: Timer | None, parent=None) -> None:
        super().__init__(_("Edit timer") if timer else _("Create new timer"),
                         _("A message the bot sends by itself every so often while you are live."),
                         "clock", parent, width=760)
        self._repo = repo
        self._timer = timer
        x = timer or Timer(name="", message="")

        self._name = QLineEdit(x.name)
        self._name.setPlaceholderText(_("Social media"))
        self._name.setMinimumHeight(40)
        self.body.addLayout(vbox(self.field_label(_("Timer name"), True), self._name, spacing=6))

        self._platforms = PlatformPicker(x.platforms)
        self.body.addLayout(vbox(self.field_label(_("Active platforms")), self._platforms, spacing=6))

        self._message = QPlainTextEdit(x.message)
        self._message.setObjectName("mono")
        self._message.setPlaceholderText(_("Follow me on social media! We have been live for $uptime playing $game"))
        self._message.setFixedHeight(90)
        insert = VariablesBar(TIMER_VARIABLES, self._insert, hint="", title=_("Insert:"))
        self.body.addLayout(vbox(self.field_label(_("Message"), True), insert, self._message, spacing=8))

        self._interval = QSpinBox()
        self._interval.setRange(1, 1440)
        self._interval.setSuffix(" min")
        self._interval.setFixedWidth(100)
        self._interval.setObjectName("mono")
        self._slider = QSlider(Qt.Horizontal)
        self._slider.setRange(1, 120)
        self._slider.valueChanged.connect(self._interval.setValue)
        self._interval.valueChanged.connect(self._sync_slider)
        self._interval.setValue(x.interval_min)
        self._sync_slider(x.interval_min)
        self._min_lines = QSpinBox()
        self._min_lines.setRange(0, 10_000)
        self._min_lines.setSuffix(" mensajes")
        self._min_lines.setFixedWidth(140)
        self._min_lines.setObjectName("mono")
        self._min_lines.setValue(x.min_lines)
        every = vbox(hbox(icon_label("timer", t.AMBER, 15), label(_("Time between messages"), bold=True), None),
                     hbox(self._slider, self._interval, spacing=12),
                     label(_("Least time between two sends."), color=t.TEXT_3, size=11), spacing=8)
        lines = vbox(hbox(icon_label("message-square", t.BLUE, 15), label(_("Chat activity needed"), bold=True), None),
                     hbox(self._min_lines, None),
                     label(_("Messages from other people since the last send."), color=t.TEXT_3, size=11), spacing=8)
        self.body.addWidget(frame("cardInner", hbox(every, lines, spacing=28, margins=(18, 14, 18, 14))))

        self._enabled = QCheckBox(_("Timer is on"))
        self._enabled.setChecked(x.enabled)
        self.body.addWidget(self._enabled)
        self._error = label("", color=t.RED, size=12, wrap=True)
        self._error.hide()
        self.body.addWidget(self._error)

        if timer:
            self.footer.addWidget(button(_("Delete"), "trash-2", "danger", self._delete, icon_color="#fca5a5"))
        self.footer.addWidget(button(_("Cancel"), slot=self.reject))
        self.footer.addStretch(1)
        self.footer.addWidget(button(_("Save timer"), "check", "primary", self._save))

    def _sync_slider(self, value: int) -> None:
        self._slider.blockSignals(True)
        self._slider.setValue(min(value, 120))
        self._slider.blockSignals(False)

    def _insert(self, var: str) -> None:
        self._message.insertPlainText(var)
        self._message.setFocus()

    def _save(self) -> None:
        data = Timer(
            id=self._timer.id if self._timer else None,
            name=self._name.text(),
            message=self._message.toPlainText().replace("\n", " "),
            interval_min=self._interval.value(),
            min_lines=self._min_lines.value(),
            platforms=self._platforms.value(),
            enabled=self._enabled.isChecked(),
        )
        try:
            if self._timer:
                self._repo.update(data)
            else:
                self._repo.add(data)
        except ValueError as exc:
            self._error.setText(str(exc))
            self._error.show()
            return
        self.accept()

    def _delete(self) -> None:
        if QMessageBox.question(self, _("Delete"), _("Delete the timer “{0}”?").format(self._timer.name)) == QMessageBox.Yes:
            self._repo.delete(self._timer.id)
            self.accept()
