"""Página «Texto a voz»: modos (comando y canje, o todo el chat), límites, voz, salida de audio y cola."""

from __future__ import annotations

import asyncio
import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtMultimedia import QMediaDevices
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QLabel,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QSlider,
    QSpinBox,
    QWidget,
)

from ..core.util import spawn
from ..core.models import Permission, Platform
from ..features.reactions import RewardLink
from .voice_detector import input_devices
from ..features.tts import (
    MAX_CHARS,
    MAX_COOLDOWN_S,
    MAX_NAME_LEN,
    MAX_QUEUE,
    MAX_RATE,
    MIN_CHARS,
    MIN_QUEUE,
    MIN_RATE,
    MODE_CHAT,
    MODE_COMMAND,
    MODE_REWARD,
    SKIP_COMMAND,
    TtsItem,
    TtsService,
    reward_links,
    voice_label,
)
from ..i18n import _
from . import theme as t
from .pager import Pager
from .commands_tab import ElidedLabel, scroll_page
from .tts_player import output_devices
from .vtube_tab import RewardDialog, RewardHost, RewardPicker
from .widgets import (
    LevelMeter,
    ModalDialog,
    Pill,
    Toggle,
    button,
    clear_layout,
    frame,
    hbox,
    icon_button,
    icon_label,
    label,
    vbox,
)

log = logging.getLogger(__name__)

MODE_LABELS = {  # en este orden se muestran los interruptores
    MODE_COMMAND: _("Command (!{command} message)"),
    MODE_REWARD: _("Channel points reward"),
    MODE_CHAT: _("Read the whole chat (works alone)"),
}
CHAT_WARNING = (
    _("With this mode ANY chat message is read out loud (except !something commands).\n\nAny viewer, even a troll or a hostile raid, can make the bot talk on your stream. The moderation filters still work and mods can silence it with !skiptts, but whatever the filters do not block will be heard.\n\nTurn on “Read all chat”?")
)
REWARD_SUBTITLE = (_("A channel points reward for text to voice: the viewer types the message when redeeming it. If it is never read, the app gives the points back."))

DEFAULT_TEST = _("Hello, this is a test of text to voice.")


def _plain(text: str, css: str = "") -> ElidedLabel:
    """El texto de los viewers nunca se interpreta como HTML."""
    lbl = ElidedLabel(text)
    lbl.setTextFormat(Qt.PlainText)
    if css:
        lbl.setStyleSheet(css)
    return lbl


def _field(text: str):
    return label(text, color=t.TEXT_2, size=12, mono=True)


def _spin(low: int, high: int, value: int, suffix: str = "") -> QSpinBox:
    s = QSpinBox()
    s.setRange(low, high)
    s.setValue(value)
    s.setSuffix(suffix)
    return s


class QueueRow(QFrame):
    def __init__(self, page: "TtsTab", item: TtsItem, position: int = 0) -> None:
        super().__init__()
        self.setObjectName("cardInner")
        text = _plain(item.text, "font-size: 14px;")
        who = _plain(item.user_name or _("Test"), f"color: {t.ACCENT_SOFT}; font-weight: 600;")
        who.setFixedWidth(130)
        number = label(f"{position}", color=t.TEXT_3, size=12, mono=True, bold=True)
        number.setFixedWidth(22)
        lay = hbox(number, who, text,
                   icon_button("trash-2", _("Remove from the queue"), lambda: page.svc.remove(item.id), t.TEXT_3, 15),
                   spacing=12, margins=(14, 10, 10, 10))
        lay.setStretchFactor(text, 1)
        self.setLayout(lay)


class TtsSettingsDialog(ModalDialog):
    """«Ajustes» del TTS: modos y límites, voz y salida. Se crea una vez y se reabre."""

    def __init__(self, parent: QWidget, cards: list[QWidget]) -> None:
        super().__init__(_("Text to voice settings"), _("What is read, limits, voice and audio output. Changes are saved right away."), "settings", parent, width=640)
        inner = QWidget()
        inner.setObjectName("ttsSettingsInner")
        inner.setStyleSheet("QWidget#ttsSettingsInner { background: transparent; }")  # solo el contenedor
        inner.setLayout(vbox(*cards, None, spacing=16, margins=(0, 0, 8, 0)))
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        area.viewport().setAutoFillBackground(False)
        area.setWidget(inner)
        # Alto fijo: si la ventana translúcida cambia de tamaño de golpe, Windows falla («UpdateLayeredWindowIndirect»)
        screen = QGuiApplication.primaryScreen()
        available = screen.availableGeometry().height() if screen else 900
        area.setFixedHeight(max(320, min(560, available - 300)))
        self.body.addWidget(area)
        self.footer.addStretch(1)
        self.footer.addWidget(button(_("Close"), slot=self.accept))


class TtsVoiceTab(QWidget):
    """Vista «Pausar cuando hablo» dentro de la página TTS: micrófono, sensibilidad con medidor y silencio."""

    def __init__(self, service: TtsService, detector, on_back, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.svc, self._detector = service, detector
        cfg = service.config
        self._on = Toggle(cfg.pause_on_voice)
        self._on.toggled.connect(self._save_on)
        self._mic = QComboBox()
        self._mic.currentIndexChanged.connect(self._save_mic)
        self._meter = LevelMeter(cfg.mic_threshold)
        self._meter.released.connect(self._save_threshold)
        self._msg = label("", color=t.RED, size=11, wrap=True)
        if detector is not None:
            detector.level.connect(self._meter.set_level)
        head = hbox(button(_("Back"), slot=on_back), label(_("Pause when I talk"), size=16, bold=True), None, spacing=12)
        card = frame("card", vbox(
            hbox(icon_label("audio-lines", t.ACCENT_SOFT, 16), label(_("PAUSE WHEN I TALK"), "sectionTitle"), None,
                 self._on, spacing=8),
            label(_("While you talk, the voice stops and the new messages wait. When you are quiet again, it goes on where it was. The music is not touched."),
                  color=t.TEXT_3, size=11, wrap=True),
            _field(_("Microphone")), self._mic,
            _field(_("Sensitivity")), self._meter,
            label(_("Talk and drag the white marker just below your voice: green means the voice pauses."),
                  color=t.TEXT_3, size=11, wrap=True),
            self._msg,
            label(_("The microphone is only used while this is on or while you see this page. With speakers, the voice can pause itself: use headphones."),
                  color=t.TEXT_3, size=11, wrap=True),
            spacing=10, margins=(22, 18, 22, 18),
        ))
        self.setLayout(vbox(scroll_page(vbox(head, card, None, spacing=16, margins=(28, 22, 28, 24))), spacing=0))

    def _fill_mics(self) -> None:
        self._mic.blockSignals(True)
        self._mic.clear()
        self._mic.addItem(_("Choose a microphone"), "")
        for dev_id, name in input_devices():
            self._mic.addItem(name, dev_id)
        self._mic.setCurrentIndex(max(0, self._mic.findData(self.svc.config.mic_device)))
        self._mic.blockSignals(False)

    def showEvent(self, event) -> None:  # noqa: N802
        self._fill_mics()
        if self._detector is not None:
            self._detector.set_meter(True)  # el medidor necesita el micrófono abierto
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        if self._detector is not None:
            self._detector.set_meter(False)
        super().hideEvent(event)

    def _save_on(self, on: bool) -> None:
        if on and not self.svc.config.mic_device:
            self._msg.setText(_("Choose a microphone first."))
            self._on.blockSignals(True)
            self._on.setChecked(False)
            self._on.blockSignals(False)
            return
        self._msg.clear()
        self.svc.update(pause_on_voice=on)

    def _save_mic(self) -> None:
        mic = self._mic.currentData()
        if mic is not None and mic != self.svc.config.mic_device:
            if not mic:  # sin micrófono la función no puede quedar encendida
                self._on.blockSignals(True)
                self._on.setChecked(False)
                self._on.blockSignals(False)
                self.svc.update(mic_device="", pause_on_voice=False)
            else:
                self.svc.update(mic_device=mic)

    def _save_threshold(self, value: int) -> None:
        if value != self.svc.config.mic_threshold:
            self.svc.update(mic_threshold=value)


class TtsBlockedTab(QWidget):
    """Vista «Usuarios bloqueados» dentro de la página TTS (como el editor de avisos de Discord)."""

    def __init__(self, service: TtsService, bus, on_back, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.svc = service
        head = hbox(button(_("Back"), slot=on_back), label(_("Blocked users"), size=16, bold=True), None, spacing=12)
        self.setLayout(vbox(scroll_page(vbox(head, self._build_card(), None, spacing=16, margins=(28, 22, 28, 24))),
                            spacing=0))
        bus.tts_changed.connect(self._refresh_blocked)
        self._refresh_blocked()

    def _build_card(self) -> QFrame:
        self._block_list = vbox(spacing=6)
        self._block_pager = Pager()
        self._block_pager.changed.connect(self._refresh_blocked)
        self._block_platform = QComboBox()
        for p in Platform:
            self._block_platform.addItem(p.label, p)
        self._block_name = QLineEdit()
        self._block_name.setPlaceholderText(_("User name"))
        self._block_name.setMaxLength(MAX_NAME_LEN + 1)
        self._block_name.returnPressed.connect(self._add_blocked)
        self._block_msg = label("", color=t.RED, size=11, wrap=True)
        return frame("card", vbox(
            hbox(icon_label("shield", t.ACCENT_SOFT, 16), label(_("BLOCKED USERS"), "sectionTitle"), None, spacing=8),
            label(_("Text to voice never reads these users, in any mode. Your own accounts (streamer and bot) are added the first time they are known; you can remove them. Add your other bots here."),
                  color=t.TEXT_3, size=11, wrap=True),
            self._block_list,
            self._block_pager,
            hbox(self._block_platform, self._block_name, button(_("Add"), "plus", "primary", self._add_blocked),
                 spacing=8),
            self._block_msg,
            spacing=10, margins=(22, 18, 22, 18),
        ))

    def _add_blocked(self) -> None:
        try:
            self.svc.block_user(Platform(self._block_platform.currentData()), self._block_name.text())
        except ValueError as exc:
            self._block_msg.setText(str(exc))
            return
        self._block_msg.clear()
        self._block_name.clear()

    def _refresh_blocked(self) -> None:
        clear_layout(self._block_list)
        blocked = self.svc.blocked_users()
        for platform, name in self._block_pager.slice(blocked):
            self._block_list.addWidget(frame("cardInner", hbox(
                Pill(platform.label, t.PLATFORM_COLORS[platform.value], size=10), _plain(name, "font-size: 13px;"),
                icon_button("trash-2", _("Remove from the list"), lambda _checked=False, p=platform, n=name: self.svc.unblock_user(p, n),
                            t.TEXT_3, 15),
                spacing=10, margins=(12, 8, 8, 8))))
        if not blocked:
            self._block_list.addWidget(label(_("Nobody is blocked."), color=t.TEXT_3, size=12))


class TtsTab(QWidget, RewardHost):
    title = _("Text to voice")
    icon = "audio-lines"

    def __init__(self, service: TtsService, bus, bot=None, parent=None, detector=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.svc = service
        # RewardPicker usa _bot y _repo de quien lo contiene (como el editor de reacciones)
        self._bot = bot
        self._repo = bot.reactions.repo if bot is not None else None
        self._rewards_loaded = False
        self._voices_loaded = False
        cfg = service.config

        # Igual que «Peticiones: ACTIVO/CERRADO» de Song Requests: verde si está activo, rojo si no
        self._enable_btn = button("", object_name="success",
                                  slot=lambda: self.svc.update(enabled=not self.svc.config.enabled))
        self._settings_btn = button(_("Settings"), "settings", slot=self._open_settings,
                                    tooltip=_("Modes, limits, voice and audio output"))
        self.actions = QWidget()
        self.actions.setLayout(hbox(self._enable_btn, self._settings_btn, spacing=10))

        # La configuración va en una ventana modal («Ajustes»), como en Song Requests; la página muestra
        # solo lo que suena y la cola
        main = QWidget()
        main.setLayout(vbox(scroll_page(vbox(self._build_status(), self._build_summary(), self._page_warn,
                                             self._build_queue(), None, spacing=16, margins=(28, 22, 28, 24))),
                            spacing=0))
        self._stack = QStackedWidget()
        self._stack.addWidget(main)
        self._stack.addWidget(TtsBlockedTab(service, bus, lambda: self._stack.setCurrentIndex(0)))
        self._stack.addWidget(TtsVoiceTab(service, detector, lambda: self._stack.setCurrentIndex(0)))
        self.setLayout(vbox(self._stack, spacing=0))
        self._settings_dlg = TtsSettingsDialog(
            self, [self._build_command(), self._build_voice(), self._build_output()])

        self._devices = QMediaDevices(self)
        self._devices.audioOutputsChanged.connect(self._fill_devices)
        self._fill_devices()
        bus.tts_changed.connect(self.reload)
        bus.commands_changed.connect(self.reload)  # el aviso de !tts apagado en Comandos
        self.reload()

    def showEvent(self, event) -> None:  # noqa: N802
        self._stack.setCurrentIndex(0)  # al volver a la página no se queda la lista abierta
        super().showEvent(event)

    def _open_settings(self) -> None:
        self._settings_dlg.open()

    # ------------------------------------------------------------- tarjetas
    def _build_status(self) -> QFrame:
        self._pill = Pill("", t.TEXT_3, size=10)
        self._now = _plain("", "font-size: 16px; font-weight: 600;")
        self._error = label("", color=t.RED, size=12, wrap=True)
        self._error.setTextFormat(Qt.PlainText)
        self._page_warn = label("", color=t.AMBER, size=12, wrap=True)  # los mismos avisos que en Ajustes
        self._page_warn.setTextFormat(Qt.PlainText)
        self._page_warn.hide()
        self._now.setMinimumHeight(30)
        head = hbox(icon_label("audio-lines", t.ACCENT, 26), self._pill, self._now,
                    button(_("Skip"), "skip-forward", slot=lambda: self.svc.skip()),
                    button(_("Clear queue"), "trash-2", slot=lambda: self.svc.clear()), spacing=14)
        head.setStretchFactor(self._now, 1)
        return frame("cardHi", vbox(head, self._error, spacing=12, margins=(24, 22, 24, 22)))

    def _build_summary(self) -> QWidget:
        """Tres tarjetas con lo configurado (cómo se activa, voz, salida); el lápiz abre «Ajustes»."""
        tiles = []
        views = {"blocked": 1, "pause": 2}  # tarjetas que abren una vista propia (índice del QStackedWidget)
        self._tile_values: dict[str, QLabel] = {}
        for key, icon, title in (("modes", "terminal", _("HOW IT TURNS ON")), ("voice", "volume-2", "VOZ"),
                                 ("output", "audio-lines", _("AUDIO OUTPUT")),
                                 ("blocked", "shield", _("BLOCKED USERS")),
                                 ("pause", "audio-lines", _("PAUSE WHEN I TALK"))):
            value = QLabel()
            value.setTextFormat(Qt.PlainText)
            value.setWordWrap(True)
            value.setStyleSheet("font-size: 14px; font-weight: 600;")
            self._tile_values[key] = value
            text = QWidget()
            text.setLayout(vbox(label(title, "sectionTitle"), value, spacing=4, margins=(0, 0, 0, 0)))
            lay = hbox(icon_label(icon, t.ACCENT_SOFT, 18), text,
                       icon_button("pencil", _("Edit") if key in views else _("Change in Settings"),
                                   (lambda _checked=False, i=views[key]: self._stack.setCurrentIndex(i))
                                   if key in views else self._open_settings, t.TEXT_2, 15),
                       spacing=12, margins=(18, 14, 12, 14))
            lay.setStretchFactor(text, 1)
            tiles.append(frame("card", lay))
        grid = QWidget()  # 2 × 2: con cuatro en una fila la voz se aplasta
        lines = []
        for pair in (tiles[:2], tiles[2:4], tiles[4:]):
            line = hbox(*pair, spacing=16)
            for tile in pair:
                line.setStretchFactor(tile, 1)
            lines.append(line)
        grid.setLayout(vbox(*lines, spacing=16))
        return grid

    def _build_queue(self) -> QFrame:
        self._queue_title = label("", "sectionTitle")
        self._queue_list = vbox(spacing=8)
        self._queue_pager = Pager()
        self._queue_pager.changed.connect(self.reload)
        return frame("card", vbox(self._queue_title, self._queue_list, self._queue_pager,
                                  spacing=12, margins=(22, 18, 22, 18)))

    def _refresh_summary(self) -> None:
        svc, cfg = self.svc, self.svc.config
        if svc.has_mode(MODE_CHAT):
            modes = _("The whole chat")
        else:
            parts = []
            if svc.has_mode(MODE_COMMAND):
                parts.append(f"!{cfg.command}")
            if svc.has_mode(MODE_REWARD):
                parts.append(_("Points reward"))
            modes = " + ".join(parts)
        self._tile_values["modes"].setText(modes)
        self._tile_values["voice"].setText(f"{voice_label(cfg.voice)} · {cfg.rate:+d}% · vol. {cfg.volume}%")
        self._tile_values["output"].setText(self._device.currentText() or _("Default"))
        self._tile_values["pause"].setText(_("On") if cfg.pause_on_voice else _("Off"))
        blocked = len(svc.blocked_users())
        self._tile_values["blocked"].setText(_("Nobody") if not blocked else _("1 user") if blocked == 1
                                             else _("{0} users").format(blocked))

    def _build_command(self) -> QFrame:
        cfg = self.svc.config
        self._command = QLineEdit(cfg.command)
        self._command.setMaxLength(33)
        self._command.editingFinished.connect(self._save_command)
        self._command_msg = label("", size=11, wrap=True)
        self._perm = QComboBox()
        for p in Permission:
            self._perm.addItem(_("All viewers") if p is Permission.EVERYONE else p.label, int(p))
        self._perm.setCurrentIndex(cfg.permission)
        self._perm.currentIndexChanged.connect(lambda _i: self.svc.update(permission=self._perm.currentData()))
        self._cooldown = _spin(0, MAX_COOLDOWN_S, cfg.cooldown_s, " s")
        self._max_chars = _spin(MIN_CHARS, MAX_CHARS, cfg.max_chars, " caracteres")
        self._max_queue = _spin(MIN_QUEUE, MAX_QUEUE, cfg.max_queue, " mensajes")
        self._cooldown.valueChanged.connect(lambda v: self.svc.update(cooldown_s=v))
        self._max_chars.valueChanged.connect(lambda v: self.svc.update(max_chars=v))
        self._max_queue.valueChanged.connect(lambda v: self.svc.update(max_queue=v))
        self._read_name = Toggle(cfg.read_name)
        self._read_name.toggled.connect(lambda on: self.svc.update(read_name=on))
        self._skip_emotes = Toggle(cfg.skip_emotes)
        self._skip_emotes.toggled.connect(lambda on: self.svc.update(skip_emotes=on))

        self._mode_toggles: dict[str, Toggle] = {}
        self._mode_labels: dict[str, QWidget] = {}
        mode_rows = []
        for mode, text in MODE_LABELS.items():
            toggle = Toggle(self.svc.has_mode(mode))
            toggle.toggled.connect(lambda on, m=mode: self._change_mode(m, on))
            self._mode_toggles[mode] = toggle
            self._mode_labels[mode] = _field(text.format(command=cfg.command))
            mode_rows.append(hbox(self._mode_labels[mode], None, toggle))
        self._mode_msg = label("", color=t.RED, size=11, wrap=True)
        self._mode_warn = label("", color=t.AMBER, size=12, wrap=True)
        self._mode_warn.setTextFormat(Qt.PlainText)

        self._command_box = QWidget()
        self._command_box.setLayout(vbox(
            _field(_("Command on Twitch and Kick:")), hbox(label("!", size=16, bold=True, mono=True), self._command, spacing=6),
            self._command_msg, _field(_("Who can use it:")), self._perm, spacing=10, margins=(0, 0, 0, 0),
        ))
        self._chat_warning = label(_("⚠ The whole chat is read out loud except commands (!something). Anyone can make the bot talk: keep an eye on the chat."), color=t.AMBER, size=12, wrap=True)
        self._cooldown_box = QWidget()
        self._cooldown_box.setLayout(vbox(_field(_("Waiting time per person:")), self._cooldown, spacing=6,
                                          margins=(0, 0, 0, 0)))
        return frame("card", vbox(
            hbox(icon_label("terminal", t.ACCENT_SOFT, 16), label(_("MODE AND LIMITS"), "sectionTitle"), None, spacing=8),
            _field(_("What is read:")), *mode_rows, self._mode_msg, self._mode_warn, self._chat_warning,
            self._command_box, self._build_rewards(),
            hbox(self._cooldown_box,
                 vbox(_field(_("Longest message:")), self._max_chars, spacing=6),
                 vbox(_field(_("Most waiting:")), self._max_queue, spacing=6), spacing=12),
            hbox(_field(_("Read who wrote it (“Pepe says: …”)")), None, self._read_name),
            hbox(_field(_("Do not read Twitch and Kick emotes")), None, self._skip_emotes),
            label(_("Moderators can skip the message with !{0}. Links are not read, nor messages that the filters block; if someone is penalized, their message leaves the queue.").format(SKIP_COMMAND),
                  color=t.TEXT_3, size=11, wrap=True),
            spacing=10, margins=(22, 18, 22, 18),
        ))

    def _build_rewards(self) -> QWidget:
        links = reward_links(self.svc.config)
        self.pickers: dict[Platform, RewardPicker] = {}
        self._reward_hint = label("", color=t.TEXT_3, size=12, wrap=True)
        self._reward_hint.setTextFormat(Qt.PlainText)  # los errores de las plataformas no son HTML
        box = QWidget()
        if self._bot is None:  # sin bot (pruebas): no hay plataformas que consultar
            box.setLayout(vbox(self._reward_hint, margins=(0, 0, 0, 0)))
            self._reward_hint.setText(_("Rewards are not available."))
            self._rewards_box = box
            return box
        for p in Platform:
            link = links.get(p)
            picker = RewardPicker(self, p, RewardLink(p, link["id"], link.get("title", "")) if link else None)
            picker.combo.currentIndexChanged.connect(lambda _i, pk=picker: self._save_reward(pk))
            self.pickers[p] = picker
        reload_rewards = icon_button("repeat", _("Reload the rewards"),
                                     lambda: spawn(self.load_rewards()), t.TEXT_2, 16, "iconBox")
        hint_row = hbox(self._reward_hint, reload_rewards, spacing=8)
        hint_row.setStretchFactor(self._reward_hint, 1)
        box.setLayout(vbox(_field(_("Reward that starts the voice:")), *self.pickers.values(), hint_row,
                           label(_("Create the reward with + so it asks for the message and the points are given back if it is not read (empty text, penalty, failure or too many redemptions waiting). Redemptions do not count toward the queue limit. With an existing reward only the text is read; the reward must ask the viewer for text."), color=t.TEXT_3, size=11, wrap=True),
                           spacing=6, margins=(0, 0, 0, 0)))
        self._rewards_box = box
        return box

    # ------------------------------------------------------- modo y premios
    def _change_mode(self, mode: str, on: bool) -> None:
        if mode == MODE_CHAT and on:
            answer = QMessageBox.warning(self, _("Read the whole chat"), CHAT_WARNING,
                                         QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Yes:
                self._sync_mode()  # el interruptor vuelve a como estaba
                return
        try:
            self.svc.set_mode(mode, on)
        except ValueError as exc:
            self._mode_msg.setText(str(exc))
        else:
            self._mode_msg.setText("")
            if mode == MODE_REWARD and on and not self._rewards_loaded:
                spawn(self.load_rewards())
        self._sync_mode()

    def _sync_mode(self) -> None:
        svc, cfg = self.svc, self.svc.config
        chat = svc.has_mode(MODE_CHAT)
        for mode, toggle in self._mode_toggles.items():
            toggle.blockSignals(True)
            toggle.setChecked(svc.has_mode(mode))
            toggle.blockSignals(False)
            toggle.setEnabled(mode == MODE_CHAT or not chat)  # «Leer todo» va solo
        self._mode_labels[MODE_COMMAND].setText(MODE_LABELS[MODE_COMMAND].format(command=cfg.command))
        self._command_box.setVisible(svc.has_mode(MODE_COMMAND))
        self._chat_warning.setVisible(chat)
        self._rewards_box.setVisible(svc.has_mode(MODE_REWARD))
        # los premios ya tienen su cooldown en la plataforma
        self._cooldown_box.setVisible(not svc.has_mode(MODE_REWARD) or svc.has_mode(MODE_COMMAND))
        warnings = []
        if svc.has_mode(MODE_REWARD) and not reward_links(cfg):
            warnings.append(_("⚠ Reward mode is on, but no reward is chosen."))
        if svc.has_mode(MODE_COMMAND) and not svc.command_enabled:
            warnings.append(_("⚠ !{0} is turned off in Commands → System commands: nobody will be able to use it.").format(cfg.command))
        self._mode_warn.setText("\n".join(warnings))
        self._mode_warn.setVisible(bool(warnings))
        self._page_warn.setText("\n".join(warnings))
        self._page_warn.setVisible(bool(warnings))

    def spawn(self, coro) -> asyncio.Future:  # lo usa RewardHost
        return asyncio.ensure_future(coro)

    def _save_reward(self, picker: RewardPicker) -> None:
        reward = picker.selected()
        self.svc.set_reward(picker.platform, reward.id if reward else "", reward.title if reward else "")

    def open_reward_dialog(self, platform: Platform) -> RewardDialog:
        dlg = RewardDialog(self._bot, platform, self, subtitle=REWARD_SUBTITLE, input_required=True)
        dlg.title_edit.setPlaceholderText(_("Voice message"))
        dlg.prompt.setPlaceholderText(_("Type what the bot will say"))
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.created.connect(self._on_reward_created)
        dlg.open()
        return dlg

    def _build_voice(self) -> QFrame:
        cfg = self.svc.config
        self._voice = QComboBox()
        self._voice.addItem(cfg.voice, cfg.voice)
        self._voice.currentIndexChanged.connect(self._save_voice)
        self._voice_msg = label("", color=t.RED, size=11, wrap=True)
        self._rate_lbl = label("", color=t.TEXT, size=12, mono=True, bold=True)
        self._volume_lbl = label("", color=t.TEXT, size=12, mono=True, bold=True)
        self._rate = self._slider(MIN_RATE, MAX_RATE, cfg.rate)
        self._volume = self._slider(0, 100, cfg.volume)
        self._update_slider_labels()
        self._test = QLineEdit(DEFAULT_TEST)
        self._test.returnPressed.connect(self._preview)
        return frame("card", vbox(
            hbox(icon_label("volume-2", t.ACCENT_SOFT, 16), label("VOZ", "sectionTitle"), None, spacing=8),
            self._voice, self._voice_msg,
            hbox(_field(_("Speed")), None, self._rate_lbl), self._rate,
            hbox(_field(_("Volume")), None, self._volume_lbl), self._volume,
            _field(_("Test:")),
            hbox(self._test, button(_("Test"), "play", "primary", self._preview), spacing=8),
            label(_("The voices come from the Microsoft Edge service: free, but they need internet."),
                  color=t.TEXT_3, size=11, wrap=True),
            spacing=10, margins=(22, 18, 22, 18),
        ))

    def _slider(self, low: int, high: int, value: int) -> QSlider:
        s = QSlider(Qt.Horizontal)
        s.setRange(low, high)
        s.setValue(value)  # antes de conectar: crear la página no debe guardar nada
        s.valueChanged.connect(lambda _v: self._update_slider_labels())
        s.sliderReleased.connect(self._save_sliders)
        s.valueChanged.connect(lambda _v, sl=s: None if sl.isSliderDown() else self._save_sliders())
        return s

    def _build_output(self) -> QFrame:
        self._device = QComboBox()
        self._device.currentIndexChanged.connect(self._save_device)
        return frame("card", vbox(
            hbox(icon_label("audio-lines", t.ACCENT_SOFT, 16), label(_("AUDIO OUTPUT"), "sectionTitle"), None, spacing=8),
            self._device,
            label(_("Pick a Wave Link channel or a virtual cable to keep the voice apart in OBS. It applies from the next message."), color=t.TEXT_3, size=11, wrap=True),
            spacing=10, margins=(22, 18, 22, 18),
        ))

    # ------------------------------------------------------------- acciones
    def _save_command(self) -> None:
        if self._command.text().strip().removeprefix("!").lower() == self.svc.config.command:
            self._command.setText(self.svc.config.command)
            return
        try:
            name = self.svc.set_command(self._command.text())
        except ValueError as exc:
            self._command_msg.setText(f"<span style='color:{t.RED}'>{exc}</span>")
            return
        self._command.setText(name)
        self._command_msg.setText(_("<span style='color:{0}'>Saved: now !{1} is used</span>").format(t.GREEN, name))

    def _save_voice(self) -> None:
        voice = self._voice.currentData()
        if voice and voice != self.svc.config.voice:
            self.svc.update(voice=voice)

    def _save_sliders(self) -> None:
        cfg = self.svc.config
        if (self._rate.value(), self._volume.value()) != (cfg.rate, cfg.volume):
            self.svc.update(rate=self._rate.value(), volume=self._volume.value())

    def _update_slider_labels(self) -> None:
        self._rate_lbl.setText(f"{self._rate.value():+d}%")
        self._volume_lbl.setText(f"{self._volume.value()}%")

    def _save_device(self) -> None:
        device = self._device.currentData()
        if device is not None and device != self.svc.config.output_device:
            self.svc.update(output_device=device)

    def _preview(self) -> None:
        if not self.svc.preview(self._test.text()):
            self._voice_msg.setText(_("Type something readable to test the voice."))
        else:
            self._voice_msg.clear()

    def _fill_devices(self) -> None:
        wanted = self.svc.config.output_device
        self._device.blockSignals(True)
        self._device.clear()
        self._device.addItem(_("Windows default"), "")
        for dev_id, name in output_devices():
            self._device.addItem(name, dev_id)
        index = self._device.findData(wanted)
        if index < 0:  # desconectado: se conserva la elección por si vuelve
            self._device.addItem(_("Device not connected (it plays on the default one)"), wanted)
            index = self._device.count() - 1
        self._device.setCurrentIndex(index)
        self._device.blockSignals(False)

    # ---------------------------------------------------------------- voces
    def showEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().showEvent(event)
        if self.svc.has_mode(MODE_REWARD) and not self._rewards_loaded:
            spawn(self.load_rewards())
        if not self._voices_loaded:  # la lista se pide a internet: solo al abrir la página
            self._voices_loaded = True
            spawn(self._load_voices())

    async def _load_voices(self) -> None:
        try:
            voices = await self.svc.list_voices()
        except Exception as exc:  # sin internet: se queda la voz guardada, se reintenta al volver
            self._voices_loaded = False
            self._voice_msg.setText(_("Could not load the list of voices. Is there internet?"))
            log.warning("TTS: no se pudo cargar la lista de voces (%s)", type(exc).__name__)
            return
        wanted = self.svc.config.voice
        self._voice.blockSignals(True)
        self._voice.clear()
        for v in voices:
            self._voice.addItem(v.label, v.name)
        index = self._voice.findData(wanted)
        if index < 0:
            self._voice.insertItem(0, wanted, wanted)
            index = 0
        self._voice.setCurrentIndex(index)
        self._voice.blockSignals(False)
        self._voice_msg.clear()

    # ------------------------------------------------------------- refresco
    def reload(self) -> None:
        svc = self.svc
        current = svc.current
        on = svc.config.enabled
        self._enable_btn.setText(_("Voice: {0}").format('ACTIVO' if on else 'APAGADO'))
        self._enable_btn.setObjectName("success" if on else "danger")
        self._enable_btn.setIcon(t.icon("radio", t.GREEN if on else t.RED, 12))
        self._enable_btn.style().unpolish(self._enable_btn)
        self._enable_btn.style().polish(self._enable_btn)
        if current is not None:
            self._pill.set("HABLANDO", t.GREEN)
        elif svc.config.enabled:
            self._pill.set(_("WAITING"), t.ACCENT_SOFT)
        else:
            self._pill.set("DESACTIVADO", t.TEXT_3)
        self._sync_mode()
        if svc.has_mode(MODE_CHAT):
            idle = _("The whole chat is read (except commands)")
        else:
            ways = {MODE_COMMAND: _("with !{0} message").format(svc.config.command), MODE_REWARD: _("redeeming the voice reward")}
            idle = _("Viewers use it ") + _(" or ").join(w for m, w in ways.items() if svc.has_mode(m))
        text = current.text if current else idle
        self._now._full = text  # noqa: SLF001 (ElidedLabel)
        self._now.setToolTip(text)
        self._now.setText(self._now.fontMetrics().elidedText(text, Qt.ElideRight, max(40, self._now.width())))
        self._error.setText(svc.last_error)
        self._error.setVisible(bool(svc.last_error))
        pending = svc.pending
        self._queue_title.setText(_("WAITING ({0})").format(len(pending)))
        clear_layout(self._queue_list)
        numbered = list(enumerate(pending, 1))
        for position, item in self._queue_pager.slice(numbered):
            self._queue_list.addWidget(QueueRow(self, item, position))
        if not pending:
            empty = label(_("No messages waiting. When someone uses text to voice, it will show here."),
                          color=t.TEXT_3, size=13, wrap=True)
            empty.setAlignment(Qt.AlignCenter)
            empty.setMinimumHeight(56)
            self._queue_list.addWidget(empty)
        self._refresh_summary()
