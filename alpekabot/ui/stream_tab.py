"""Página «Directo»: ver y cambiar el título y la categoría en Twitch y Kick.

Un título y una categoría comunes y se elige en qué plataformas aplicarlos. La
categoría se busca mientras se escribe (en la primera plataforma elegida) y al
aplicarla cada plataforma usa su coincidencia exacta o, si no, la más parecida.
"""

from __future__ import annotations

import asyncio
import logging

from PySide6.QtCore import QStringListModel, Qt, QTimer
from PySide6.QtWidgets import QBoxLayout, QComboBox, QCompleter, QFrame, QLabel, QLineEdit, QStackedWidget, QWidget

from ..core.util import spawn
from ..core.models import ConnectionState, Permission, Platform, StreamInfo
from ..features.stream_control import category_text
from ..platforms.base import PlatformError, open_in_browser
from ..platforms.twitch.client import MAX_TITLE_LEN
from ..i18n import _
from . import theme as t
from .commands_tab import scroll_page
from .schedule_view import ScheduleView
from .widgets import FlexWidth, Pill, PlatformPicker, button, frame, hbox, icon_label, label, vbox

TICK_MS = 1000  # el reloj del directo avanza cada segundo, solo mientras la página se ve

log = logging.getLogger(__name__)

SEARCH_DELAY_MS = 400
STATUS_COL_W = 420  # ancho máximo de la tarjeta «Estado actual» (columna derecha)
QWIDGETSIZE_MAX = 16777215  # sin tope de ancho


class _Elided(QLabel):
    """Una línea recortada con «…»; ``set_full`` cambia el texto (ElidedLabel es solo de texto fijo)."""

    def __init__(self, css: str) -> None:
        super().__init__()
        self._full = ""
        self.setTextFormat(Qt.PlainText)  # títulos ajenos: nunca como HTML
        self.setStyleSheet(css)
        self.setMinimumWidth(80)

    def set_full(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._elide()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        self.setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(40, self.width())))


class StatCard(QFrame):
    """Cifra grande con su título (espectadores, tiempo en directo…)."""

    def __init__(self, icon: str, caption: str, color: str) -> None:
        super().__init__()
        self.setObjectName("cardInner")
        self._value = label("—", size=28, bold=True, mono=True)
        self._hint = _Elided(f"color: {t.TEXT_3}; font-size: 11px;")
        self.setLayout(vbox(hbox(icon_label(icon, color, 16), label(caption, "sectionTitle"), None, spacing=8),
                            self._value, self._hint, spacing=6, margins=(18, 14, 18, 14)))

    def show_value(self, value: str, hint: str = "") -> None:
        self._value.setText(value)
        self._hint.set_full(hint)


class PlatformStatus(QFrame):
    """Tarjeta con el estado de una plataforma: espectadores, tiempo, título, categoría y accesos rápidos."""

    def __init__(self, platform: Platform, on_open, on_clip) -> None:
        super().__init__()
        self.setObjectName("cardInner")
        self.platform = platform
        self._info = StreamInfo(platform)
        color = t.PLATFORM_COLORS[platform.value]
        self.setStyleSheet(f"QFrame#cardInner {{ border-left: 3px solid {color}; }}")  # franja del color de la plataforma
        self._pill = Pill("", t.TEXT_3, size=10)
        self.title_label = _Elided("font-size: 14px; font-weight: 600;")
        self.game_label = _Elided(f"color: {t.TEXT_2}; font-size: 12px;")
        self._viewers = label("—", size=22, bold=True, mono=True)
        self._clock = label("—", size=22, bold=True, mono=True)
        self.open_btn = button(_("Open channel"), "external-link", slot=lambda: on_open(platform))
        self.clip_btn = button(_("Make clip"), "scissors", slot=lambda: on_clip(platform))
        head = hbox(icon_label("tv" if platform is Platform.TWITCH else "zap", color, 16),
                    label(platform.label, size=13, bold=True), None, self._pill, spacing=8)
        numbers = hbox(vbox(self._viewers, label(_("viewers"), color=t.TEXT_3, size=11), spacing=0),
                       vbox(self._clock, label(_("live time"), color=t.TEXT_3, size=11), spacing=0),
                       None, spacing=28)
        self.setLayout(vbox(head, numbers, self.title_label, self.game_label,
                            hbox(self.open_btn, self.clip_btn, None, spacing=8), spacing=8, margins=(16, 14, 14, 14)))

    def show_info(self, connected: bool, info: StreamInfo) -> None:
        self._info = info
        if not connected:
            self._pill.set(_("NOT CONNECTED"), t.TEXT_3)
        elif info.is_live:
            self._pill.set(_("LIVE"), t.RED)
        else:
            self._pill.set("OFFLINE", t.TEXT_2)
        self._viewers.setText("—" if info.viewers is None or not info.is_live else f"{info.viewers:,}")
        self.title_label.set_full(info.title or ("—" if connected else _("Connect the platform to see it")))
        self.game_label.set_full(_("Category: {0}").format(info.game) if info.game else _("No category"))
        self.open_btn.setEnabled(connected)
        self.clip_btn.setEnabled(connected and info.is_live)
        self.clip_btn.setToolTip("" if info.is_live else _("Only while you are live"))
        self.tick()

    def tick(self) -> None:
        """Pone al día el reloj (cada segundo mientras la página se ve)."""
        self._clock.setText(self._info.uptime_clock)


class StreamTab(QWidget):
    title = _("Live (title and category)")
    icon = "radio"

    def __init__(self, bot, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self._bot = bot
        self._busy = False
        self._search_task: asyncio.Task | None = None
        self.actions = None

        self._status = {p: PlatformStatus(p, self._open_channel, self._make_clip) for p in Platform}
        status_card = frame("card", vbox(label(_("CURRENT STATUS"), "sectionTitle"), *self._status.values(),
                                         spacing=12, margins=(20, 16, 20, 18)))
        self._kpi_viewers = StatCard("users", _("VIEWERS"), t.ACCENT)
        self._kpi_time = StatCard("clock", _("TIME LIVE"), t.GREEN)
        self._kpi_live = StatCard("radio", _("LIVE ON"), t.RED)
        kpis = hbox(self._kpi_viewers, self._kpi_time, self._kpi_live, spacing=16)
        for i in range(3):
            kpis.setStretchFactor(kpis.itemAt(i).widget(), 1)
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(TICK_MS)
        self._clock_timer.timeout.connect(self._tick)

        self._picker = PlatformPicker(frozenset(bot.stream.connected() or Platform))

        self._title_edit = QLineEdit()
        self._title_edit.setPlaceholderText(_("Stream title"))
        self._title_edit.setMaxLength(MAX_TITLE_LEN)
        self._title_count = label("", color=t.TEXT_3, size=11, mono=True)
        self._title_edit.textChanged.connect(self._update_count)

        self._game_edit = QLineEdit()
        self._game_edit.setPlaceholderText(_("Search a category (for example Just Chatting, Minecraft)"))
        self._game_model = QStringListModel(self)
        completer = QCompleter(self._game_model, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        self._game_edit.setCompleter(completer)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DELAY_MS)
        self._search_timer.timeout.connect(self._start_search)
        self._game_edit.textEdited.connect(lambda _t: self._search_timer.start())
        self._search_hint = label("", color=t.TEXT_3, size=11)

        self._apply_title = button(_("Apply title"), "check", "primary", self._on_apply_title)
        self._apply_game = button(_("Apply category"), "check", "primary", self._on_apply_game)
        current = button(_("Use current"), "refresh-cw", slot=self._fill_current,
                         tooltip=_("Copies the current title and category into the fields"))
        self._result = label("", size=12, wrap=True)
        self._result.setTextFormat(Qt.PlainText)

        self._clip_perm = QComboBox()
        for p in Permission:
            self._clip_perm.addItem(_("All viewers") if p is Permission.EVERYONE else p.label, int(p))
        self._clip_perm.setCurrentIndex(self._clip_perm.findData(int(bot.stream.clip_permission)))
        self._clip_perm.currentIndexChanged.connect(self._on_clip_permission)

        edit_card = frame("cardHi", vbox(
            hbox(label(_("CHANGE"), "sectionTitle"), None,
                 button(_("Stream calendar"), "clock", slot=lambda: self._stack.setCurrentIndex(1),
                        tooltip=_("Plan your next streams on your Twitch schedule")), current),
            label(_("Apply on"), color=t.TEXT_2, size=12), self._picker,
            label(_("Title"), color=t.TEXT_2, size=12),
            hbox(self._title_edit, self._title_count, self._apply_title, spacing=10),
            label(_("Category"), color=t.TEXT_2, size=12),
            hbox(self._game_edit, self._apply_game, spacing=10),
            self._search_hint,
            self._result,
            label(_("Who can use !clip (makes a clip of your stream)"), color=t.TEXT_2, size=12),
            self._clip_perm,
            label(_("In chat: !title and !game (mods can change them; “!title twitch …” changes just one platform)."), color=t.TEXT_3, size=11, wrap=True),
            spacing=10, margins=(22, 18, 22, 20)))

        right = self._right = FlexWidth(STATUS_COL_W, 280)
        right.setLayout(vbox(status_card, None))
        left = QWidget()
        left.setLayout(vbox(edit_card, None))
        columns = self._columns = hbox(left, right, spacing=22)
        columns.setStretchFactor(left, 1)
        columns.setStretchFactor(right, 1)
        # El calendario es una subvista de esta página (no una sección aparte): el botón la abre y «Volver» regresa
        self._stack = QStackedWidget()
        self._stack.addWidget(scroll_page(vbox(kpis, columns, None, spacing=20, margins=(28, 22, 28, 24))))
        self._stack.addWidget(ScheduleView(bot, lambda: self._stack.setCurrentIndex(0)))
        self.setLayout(vbox(self._stack, spacing=0))

        bot.bus.stream_status.connect(lambda _info: self.refresh())
        bot.bus.connection_state.connect(lambda *_args: self.refresh())
        self._update_count()
        self.refresh()

    def _on_clip_permission(self, _index: int) -> None:
        self._bot.stream.set_clip_permission(Permission(self._clip_perm.currentData()))
        self._bot.bus.commands_changed.emit()  # la página Comandos muestra el permiso nuevo

    def set_compact(self, compact: bool) -> None:
        """Ventana estrecha: la tarjeta de estado pasa debajo de la de edición (una sola columna)."""
        if compact == getattr(self, "_compact", False):
            return
        self._compact = compact
        self._columns.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
        self._right.setMaximumWidth(QWIDGETSIZE_MAX if compact else STATUS_COL_W)  # a todo el ancho si va debajo

    # ------------------------------------------------------------- estado
    def refresh(self) -> None:
        for p, card in self._status.items():
            client = self._bot.platforms[p]
            card.show_info(client.state is ConnectionState.CONNECTED, client.stream_info)
        self._update_kpis()
        self._set_enabled()

    def _update_kpis(self) -> None:
        live = [(p, c.stream_info) for p, c in self._bot.platforms.items()
                if c.state is ConnectionState.CONNECTED and c.stream_info.is_live]
        counted = [(p, i.viewers) for p, i in live if i.viewers is not None]
        self._kpi_viewers.show_value(f"{sum(v for _p, v in counted):,}" if counted else "—",
                                     " · ".join(f"{p.label} {v:,}" for p, v in counted))
        started = [i for _p, i in live if i.started_at is not None]
        first = min(started, key=lambda i: i.started_at, default=None)
        self._kpi_time.show_value(first.uptime_clock if first else "—",
                                  _("since {0}").format(first.started_at.astimezone().strftime("%H:%M")) if first else "")
        self._kpi_live.show_value(f"{len(live)}/{len(Platform)}",
                                  ", ".join(p.label for p, _i in live) or _("You are not live"))

    def _tick(self) -> None:
        for card in self._status.values():
            card.tick()
        self._update_kpis()

    def _open_channel(self, platform: Platform) -> None:
        url = self._bot.platforms[platform].channel_url
        if url:
            spawn(open_in_browser(url))

    def _make_clip(self, platform: Platform) -> None:
        spawn(self._clip(platform))

    async def _clip(self, platform: Platform) -> None:
        try:
            url = await self._bot.stream.make_clip(platform)
        except PlatformError as exc:
            self._show_result(_("The clip could not be made: {0}").format(exc), False)
            return
        self._show_result(_("Clip created: {0}").format(url) if url else _("Wait a little before making another clip."),
                          bool(url))

    def _set_enabled(self) -> None:
        any_on = bool(self._bot.stream.connected())
        for b in (self._apply_title, self._apply_game):
            b.setEnabled(any_on and not self._busy)
            b.setToolTip("" if any_on else _("Connect Twitch or Kick first"))

    def showEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().showEvent(event)
        self._clock_timer.start()  # el reloj solo corre mientras la página se ve
        self._tick()
        if not self._title_edit.text() and not self._game_edit.text():
            self._fill_current()

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().hideEvent(event)
        self._clock_timer.stop()

    def _fill_current(self) -> None:
        """Rellena los campos con lo de la primera plataforma elegida que tenga datos."""
        chosen = [p for p in Platform if p in self._picker.value()] or list(Platform)
        infos = [self._bot.platforms[p].stream_info for p in chosen]
        title = next((i.title for i in infos if i.title), "")
        game = next((i.game for i in infos if i.game), "")
        if title:
            self._title_edit.setText(title[:MAX_TITLE_LEN])
        if game:
            self._game_edit.setText(game)

    def _update_count(self) -> None:
        self._title_count.setText(f"{len(self._title_edit.text())}/{MAX_TITLE_LEN}")

    # ------------------------------------------------------------ búsqueda
    def _start_search(self) -> None:
        query = self._game_edit.text().strip()
        targets = self._targets()
        if len(query) < 2 or not targets:
            return
        if self._search_task is not None and not self._search_task.done():
            self._search_task.cancel()
        self._search_task = asyncio.ensure_future(self._search(targets[0], query))

    async def _search(self, platform: Platform, query: str) -> None:
        self._search_hint.setText(_("Searching on {0}…").format(platform.label))
        try:
            found = await self._bot.stream.search(platform, query)
        except PlatformError as exc:
            self._search_hint.setText(str(exc))
            return
        if self._game_edit.text().strip() != query:
            return  # ya escribió otra cosa
        names = list(dict.fromkeys(c.name for c in found))
        self._game_model.setStringList(names)
        self._search_hint.setText(_("{0} results on {1}").format(len(names), platform.label) if names
                                  else _("No results on {0}").format(platform.label))
        if names and self._game_edit.hasFocus():
            self._game_edit.completer().complete()

    # ------------------------------------------------------------- aplicar
    def _targets(self) -> list[Platform]:
        connected = set(self._bot.stream.connected())
        return [p for p in Platform if p in self._picker.value() and p in connected]

    def _show_result(self, text: str, ok: bool) -> None:
        self._result.setStyleSheet(f"color: {t.GREEN if ok else t.RED}; font-size: 12px;")
        self._result.setText(text)

    def _check(self, value: str, what: str) -> list[Platform] | None:
        if not value.strip():
            self._show_result(_("Type {0}.").format(what), False)
            return None
        targets = self._targets()
        if not targets:
            self._show_result(_("Choose at least one connected platform."), False)
            return None
        return targets

    def _on_apply_title(self) -> None:
        text = self._title_edit.text()
        targets = self._check(text, _("a title"))
        if targets:
            spawn(self.apply_title(text, targets))

    def _on_apply_game(self) -> None:
        text = self._game_edit.text()
        targets = self._check(text, _("a category"))
        if targets:
            spawn(self.apply_category(text, targets))

    async def apply_title(self, text: str, targets: list[Platform]) -> None:
        results = await self._busy_while(self._bot.stream.set_title(text, targets))
        done = [p.label for p, e in results.items() if not e]
        self._report(results, _("Title changed on {0}.").format(_(" and ").join(done)) if done else "")

    async def apply_category(self, text: str, targets: list[Platform]) -> None:
        results, applied = await self._busy_while(self._bot.stream.set_category(text, targets))
        self._report(results, category_text(applied) if applied else "")
        if applied:
            self._game_edit.setText(next(iter(applied.values())).name)

    async def _busy_while(self, coro):
        self._busy = True
        self._set_enabled()
        self._show_result(_("Applying…"), True)
        try:
            return await coro
        finally:
            self._busy = False
            self._set_enabled()

    def _report(self, results: dict, ok_text: str) -> None:
        failed = [f"{p.label}: {e}" for p, e in results.items() if e]
        self._show_result("\n".join(([ok_text] if ok_text else []) + failed), not failed)
