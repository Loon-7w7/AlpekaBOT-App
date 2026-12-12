"""Calendario de streams: subvista de «Directo», una cuadrícula por meses con el horario de Twitch.

Solo Twitch (Kick no tiene API de horario). Clic en un día = planear ahí; clic en un stream = editarlo.
Cada cambio se manda a Twitch y el mes se vuelve a leer.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from PySide6.QtCore import QDate, QDateTime, QLocale, Qt
from PySide6.QtWidgets import (QCheckBox, QDateTimeEdit, QFrame, QGridLayout, QLineEdit, QMessageBox, QPushButton,
                               QSizePolicy, QSpinBox, QWidget)

from .. import i18n
from ..core.models import Category, Platform, ScheduleSegment
from ..core.util import spawn
from ..features.stream_control import best_category, utc_offset_text, when_text
from ..i18n import _
from ..platforms.base import PlatformError
from ..platforms.twitch.client import MAX_TITLE_LEN, SCHEDULE_MAX_MINUTES, SCHEDULE_MIN_MINUTES
from . import theme as t
from .commands_tab import scroll_page
from .widgets import ModalDialog, button, clear_layout, frame, hbox, icon_button, label, vbox

log = logging.getLogger(__name__)

DEFAULT_MINUTES = 120
DEFAULT_HOUR = 20  # hora que se propone al planear desde un día
CELL_MIN_H = 104
CHIPS_PER_DAY = 3
WEEKS = 6  # filas fijas: así el calendario no cambia de alto de un mes a otro


def _minutes(seg: ScheduleSegment) -> int:
    return round((seg.end - seg.start).total_seconds() / 60) if seg.end else DEFAULT_MINUTES


def _locale() -> QLocale:
    return QLocale(i18n.current())


class ScheduleDialog(ModalDialog):
    """Planear un stream nuevo o editar uno del horario (con borrar y cancelar ese día)."""

    def __init__(self, bot, segment: ScheduleSegment | None, on_saved, parent=None, day: date | None = None,
                 on_delete=None, on_toggle=None) -> None:
        super().__init__(_("Edit stream") if segment else _("Plan a stream"),
                         _("It is saved in your Twitch schedule, where your viewers can see it."),
                         "clock", parent, width=620)
        self._bot, self._segment, self._on_saved = bot, segment, on_saved

        self._title = QLineEdit(segment.title if segment else "")
        self._title.setMaxLength(MAX_TITLE_LEN)
        self._title.setPlaceholderText(_("Stream title"))
        self._game = QLineEdit(segment.category if segment else "")
        self._game.setPlaceholderText(_("Category (for example Just Chatting)"))
        if segment:
            start = segment.start.astimezone()
        elif day:
            start = datetime.combine(day, time(DEFAULT_HOUR))
        else:
            start = (datetime.now() + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
        self._start = QDateTimeEdit(QDateTime(start.replace(tzinfo=None)))
        self._start.setDisplayFormat("yyyy-MM-dd  HH:mm")
        self._start.setCalendarPopup(True)
        self._minutes = QSpinBox()
        self._minutes.setRange(SCHEDULE_MIN_MINUTES, SCHEDULE_MAX_MINUTES)
        self._minutes.setSingleStep(30)
        self._minutes.setSuffix(" min")
        self._minutes.setValue(_minutes(segment) if segment else DEFAULT_MINUTES)

        self.body.addLayout(vbox(self.field_label(_("Title")), self._title, spacing=6))
        self.body.addLayout(vbox(self.field_label(_("Category")), self._game, spacing=6))
        self.body.addLayout(hbox(
            vbox(self.field_label(_("Start"), hint=utc_offset_text(start.astimezone())), self._start, spacing=6),
            vbox(self.field_label(_("Duration")), self._minutes, spacing=6), spacing=16))
        self._weekly = QCheckBox(_("Repeat every week"))
        if segment is None:
            self.body.addWidget(self._weekly)
        elif segment.recurring:
            self._start.setEnabled(False)  # shortcut: Twitch cambia toda la serie; para mover la hora, borrar y crear de nuevo
            self.body.addWidget(label(_("This stream repeats every week. To change its day or time, delete it and plan a new one."),
                                      color=t.TEXT_3, size=11, wrap=True))
        self._error = label("", color=t.RED, size=12, wrap=True)
        self._error.hide()
        self.body.addWidget(self._error)

        self._save_btn = button(_("Save"), "check", "primary", self._save)
        if segment:
            self.footer.addWidget(button(_("Delete"), "trash-2", "danger", lambda: self._act(on_delete), icon_color="#fca5a5"))
            self.footer.addWidget(button(
                _("Bring this day back") if segment.canceled else _("Cancel only this day"),
                "history" if segment.canceled else "ban", slot=lambda: self._act(on_toggle)))
        self.footer.addWidget(button(_("Cancel"), slot=self.reject))
        self.footer.addStretch(1)
        self.footer.addWidget(self._save_btn)

    def _act(self, fn) -> None:
        self.reject()
        if fn is not None:
            fn(self._segment)

    def _fail(self, text: str) -> None:
        self._error.setText(text)
        self._error.show()

    def _save(self) -> None:
        start = self._start.dateTime().toPython().astimezone()  # hora del PC
        if self._segment is None and start <= datetime.now().astimezone():
            self._fail(_("Pick a date and time in the future."))
            return
        self._error.hide()
        self._save_btn.setEnabled(False)
        spawn(self._run(start))

    async def _category(self, text: str) -> Category:
        found = await self._bot.stream.search(Platform.TWITCH, text)
        category = best_category(text, found)
        if category is None:
            raise PlatformError(_("I could not find the category “{0}”").format(text))
        return category

    async def _run(self, start: datetime) -> None:
        client = self._bot.platforms[Platform.TWITCH]
        seg, title, game, minutes = self._segment, self._title.text().strip(), self._game.text().strip(), self._minutes.value()
        try:
            if seg is None:
                await client.schedule_create(start, minutes, title, await self._category(game) if game else None,
                                             self._weekly.isChecked())
            else:
                moved = start != seg.start.astimezone() and not seg.recurring
                await client.schedule_update(
                    seg.id, start=start if moved else None,
                    minutes=minutes if minutes != _minutes(seg) else None,
                    title=title if title != seg.title else None,
                    category=await self._category(game) if game and game != seg.category else None)
        except PlatformError as exc:
            self._fail(str(exc))
            self._save_btn.setEnabled(True)
            return
        self.accept()
        self._on_saved()


class _Cell(QFrame):
    """Un día del calendario: su número y sus streams. Clic en el hueco = planear un stream ese día."""

    def __init__(self, day: date, in_month: bool, on_day) -> None:
        super().__init__()
        self._day, self._on_day = day, on_day
        today = day == date.today()
        self.setObjectName("cardInner")
        self.setMinimumHeight(CELL_MIN_H)
        self.setMinimumWidth(0)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(_("Plan a stream on this day"))
        if today:
            self.setStyleSheet(f"QFrame#cardInner {{ border: 1px solid {t.ACCENT}; }}")
        elif not in_month:
            self.setStyleSheet(f"QFrame#cardInner {{ background: transparent; }}")
        number = label(str(day.day), size=11, bold=today, mono=True,
                       color=t.ACCENT_SOFT if today else (t.TEXT_2 if in_month else t.TEXT_4))
        self.box = vbox(number, spacing=3, margins=(6, 5, 6, 5))
        self.setLayout(self.box)

    def add_segments(self, segments: list[ScheduleSegment], on_edit) -> None:
        for seg in segments[:CHIPS_PER_DAY]:
            self.box.addWidget(_chip(seg, on_edit))
        if len(segments) > CHIPS_PER_DAY:
            self.box.addWidget(label(_("+{0} more").format(len(segments) - CHIPS_PER_DAY), color=t.TEXT_3, size=10))
        self.box.addStretch(1)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt)
        self._on_day(self._day)


def _chip(seg: ScheduleSegment, on_edit) -> QPushButton:
    hour = seg.start.astimezone().strftime("%H:%M")
    b = QPushButton(f"{hour} {seg.title}".strip())
    edge = t.RED if seg.canceled else (t.ACCENT if seg.recurring else t.BLUE)
    b.setStyleSheet(
        f"QPushButton {{ text-align: left; padding: 2px 6px; font-size: 11px; color: {t.TEXT_3 if seg.canceled else t.TEXT};"
        f" background: {t.alpha(edge, 0.16)}; border: none; border-left: 3px solid {edge}; border-radius: 4px; }}"
        f" QPushButton:hover {{ background: {t.alpha(edge, 0.32)}; }}")
    b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)  # el texto largo se recorta en vez de ensanchar la columna
    b.setCursor(Qt.PointingHandCursor)
    tip = [when_text(seg.start), seg.title or _("No title"), seg.category or _("No category")]
    if seg.recurring:
        tip.append(_("EVERY WEEK"))
    if seg.canceled:
        tip.append(_("CANCELED"))
    b.setToolTip("\n".join(tip))
    b.clicked.connect(lambda: on_edit(seg))
    return b


class ScheduleView(QWidget):
    """Calendario mensual con los streams del horario de Twitch."""

    def __init__(self, bot, on_back, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self._bot = bot
        self._segments: list[ScheduleSegment] = []
        self._month = date.today().replace(day=1)
        self._grid = QGridLayout()
        self._grid.setSpacing(6)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._month_label = label("", size=17, bold=True)
        self._note = label("", color=t.TEXT_2, size=12, wrap=True)
        self._new = button(_("Plan a stream"), "plus", "primary", lambda: self._edit(None))
        nav = hbox(icon_button("chevron-left", _("Previous month"), lambda: self._shift(-1)),
                   self._month_label,
                   icon_button("chevron-right", _("Next month"), lambda: self._shift(1)),
                   button(_("Today"), slot=self._today), None, spacing=8)
        head = hbox(button(_("Back to live"), "chevron-left", slot=on_back), None, self._new)
        body = vbox(head, nav,
                    label(_("Your Twitch schedule. Viewers see it on your channel. Kick has no schedule, so this is Twitch only."),
                          color=t.TEXT_3, size=11, wrap=True),
                    self._note, self._grid, None, spacing=14, margins=(28, 22, 28, 24))
        self.setLayout(vbox(scroll_page(body), spacing=0))
        bot.bus.connection_state.connect(lambda *_args: self._sync())
        self._sync()

    @property
    def _twitch(self):
        return self._bot.platforms[Platform.TWITCH]

    def _first_day(self) -> date:
        """Primer día de la cuadrícula: el lunes de la semana en que empieza el mes."""
        return self._month - timedelta(days=self._month.weekday())

    def _sync(self) -> None:
        connected = self._twitch.is_connected
        self._new.setEnabled(connected)
        self._new.setToolTip("" if connected else _("Connect the Twitch streamer account first"))
        if not connected:
            self._segments = []
            self._note.setText(_("Connect the Twitch streamer account to see and plan your streams."))
        self._render()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().showEvent(event)
        self.reload()

    def _shift(self, months: int) -> None:
        year, index = divmod(self._month.year * 12 + self._month.month - 1 + months, 12)
        self._month = date(year, index + 1, 1)
        self._render()
        self.reload()

    def _today(self) -> None:
        self._month = date.today().replace(day=1)
        self._render()
        self.reload()

    def reload(self) -> None:
        if self._twitch.is_connected:
            spawn(self._load(self._month))

    async def _load(self, month: date) -> None:
        start = datetime.combine(self._first_day(), time()).astimezone()
        try:
            segments = await self._twitch.schedule_list(start)
        except PlatformError as exc:
            segments = []
            self._note.setText(str(exc))
        else:
            self._note.setText("")
        if month == self._month:  # si ya cambió de mes, esta respuesta llega tarde
            self._segments = segments
            self._render()

    def _render(self) -> None:
        clear_layout(self._grid)
        name = _locale().toString(QDate(self._month.year, self._month.month, 1), "MMMM yyyy")
        self._month_label.setText(name[:1].upper() + name[1:])
        for col in range(7):
            self._grid.addWidget(label(_locale().dayName(col + 1, QLocale.ShortFormat).upper(), color=t.TEXT_3, size=10,
                                       bold=True), 0, col, Qt.AlignHCenter)
            self._grid.setColumnStretch(col, 1)
        by_day: dict[date, list[ScheduleSegment]] = defaultdict(list)
        for seg in sorted(self._segments, key=lambda s: s.start):
            by_day[seg.start.astimezone().date()].append(seg)
        first = self._first_day()
        for i in range(WEEKS * 7):
            day = first + timedelta(days=i)
            cell = _Cell(day, day.month == self._month.month, self._plan_on)
            cell.add_segments(by_day.get(day, []), self._edit)
            self._grid.addWidget(cell, 1 + i // 7, i % 7)
            if i % 7 == 0:  # lunes: botón para publicar esa semana (lunes a domingo) en Discord
                send = icon_button("send", _("Send this week to Discord"),
                                   lambda _checked=False, monday=day: self._send_week(monday))
                send.setEnabled(self._twitch.is_connected)
                self._grid.addWidget(send, 1 + i // 7, 7, Qt.AlignTop)

    def _send_week(self, monday: date) -> None:
        spawn(self._publish(monday))

    async def _publish(self, monday: date) -> None:
        sunday = monday + timedelta(days=6)
        week = [s for s in self._segments if monday <= s.start.astimezone().date() <= sunday]
        self._note.setText(_("Sending to Discord…"))
        error = await self._bot.discord.send_schedule(monday, week)
        self._note.setText(error or _("Week sent to Discord."))

    def _plan_on(self, day: date) -> None:
        if self._twitch.is_connected:
            self._edit(None, day)

    def _edit(self, seg: ScheduleSegment | None, day: date | None = None) -> None:
        ScheduleDialog(self._bot, seg, self.reload, self, day, self._delete, self._toggle).open()

    def _toggle(self, seg: ScheduleSegment) -> None:
        spawn(self._change(self._twitch.schedule_update(seg.id, canceled=not seg.canceled)))

    def _delete(self, seg: ScheduleSegment) -> None:
        text = _("Delete this stream from your schedule?")
        if seg.recurring:
            text += " " + _("It repeats every week, so all its repeats are deleted.")
        if QMessageBox.question(self, _("Delete stream"), text) == QMessageBox.Yes:
            spawn(self._change(self._twitch.schedule_delete(seg.id)))

    async def _change(self, coro) -> None:
        try:
            await coro
        except PlatformError as exc:
            self._note.setText(str(exc))
            return
        self.reload()
