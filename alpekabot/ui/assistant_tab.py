"""Página «Asistente de voz»: activarlo, micrófono, palabra de activación, atajo y frases de cada orden."""

from __future__ import annotations

from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QComboBox, QFrame, QKeySequenceEdit, QLineEdit, QStackedWidget, QWidget

from ..features.assistant import DEFAULT_PHRASES, KINDS, OrderKind, is_enabled, parse, phrases_for
from ..i18n import _
from . import theme as t
from .commands_tab import scroll_page
from .hotkey import parse_hotkey
from .voice_detector import input_devices
from ..integrations import speech
from .widgets import LevelMeter, Pill, Toggle, button, frame, hbox, icon_label, label, vbox

DEFAULT_WAKE = "alpeka"


def _status_text(status: str) -> tuple[str, str]:
    return {
        "off": (_("OFF"), t.TEXT_3),
        "downloading": (_("DOWNLOADING THE VOICE MODEL…"), t.AMBER),
        "loading": (_("LOADING…"), t.AMBER),
        "listening": (_("LISTENING"), t.GREEN),
        "error": (_("ERROR"), t.RED),
    }.get(status, (status, t.TEXT_3))


class OrderRow(QFrame):
    """Una línea de la lista: nombre, estado y botón para configurarla."""

    def __init__(self, service, kind: OrderKind, on_open) -> None:
        super().__init__()
        self.setObjectName("cardHi")
        self._svc, self._key = service, kind.key
        self._pill = Pill("", t.TEXT_3, size=10)
        self.setLayout(hbox(
            vbox(label(kind.name, size=14, bold=True), label(kind.description, color=t.TEXT_3, size=12, wrap=True),
                 spacing=2),
            self._pill, button(_("Configure"), "settings", slot=lambda: on_open(kind.key)),
            spacing=14, margins=(20, 14, 20, 14)))
        service.bus.assistant_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        on = is_enabled(self._svc.config, self._key)
        self._pill.set(_("ON") if on else _("OFF"), t.GREEN if on else t.TEXT_3)


class OrderEditor(QWidget):
    """Configuración de una orden: activarla, sus frases y una prueba en vivo (no ejecuta nada)."""

    def __init__(self, service, kind: OrderKind, on_back) -> None:
        super().__init__()
        self._svc, self._kind = service, kind
        self._on = Toggle(is_enabled(service.config, kind.key))
        self._on.toggled.connect(lambda on: service.set_order_enabled(kind.key, on))
        self._phrases = QLineEdit("; ".join(phrases_for(service.config)[kind.key]))
        self._phrases.editingFinished.connect(self._save)
        self._try = QLineEdit()
        self._try.setPlaceholderText(_("Type what you would say"))
        self._try.textChanged.connect(self._preview)
        self._result = label("", color=t.TEXT_3, size=12, wrap=True)
        head = hbox(button(_("Back"), slot=on_back), label(kind.name, size=16, bold=True), None, self._on, spacing=12)
        card = frame("card", vbox(
            label(kind.description, color=t.TEXT_2, size=12, wrap=True),
            label(_("Phrases"), color=t.TEXT_2, size=12), self._phrases,
            label(_("Separate them with “;”. {0}").format(
                _("What you say after the phrase is the name.") if kind.needs_name else
                _("Nothing else is needed after the phrase.")), color=t.TEXT_3, size=11, wrap=True),
            hbox(label(_("Example: {0}").format(kind.example), color=t.TEXT_3, size=11, wrap=True), None,
                 button(_("Restore"), slot=self._restore), spacing=8),
            spacing=10, margins=(22, 18, 22, 18)))
        test = frame("card", vbox(label(_("TRY IT"), "sectionTitle"), self._try, self._result,
                                  spacing=10, margins=(22, 18, 22, 18)))
        self.setLayout(vbox(scroll_page(vbox(head, card, test, None, spacing=16, margins=(28, 22, 28, 24))),
                            spacing=0))

    def _save(self) -> None:
        self._svc.set_phrases(self._kind.key, self._phrases.text().split(";"))
        self._phrases.setText("; ".join(phrases_for(self._svc.config)[self._kind.key]))
        self._preview()

    def _restore(self) -> None:
        self._svc.set_phrases(self._kind.key, [])
        self._phrases.setText("; ".join(DEFAULT_PHRASES[self._kind.key]))
        self._preview()

    def _preview(self) -> None:
        """Qué haría con esa frase (sin la palabra de activación, como con el atajo)."""
        text = self._try.text().strip()
        if not text:
            self._result.setText("")
            return
        order = parse(text, self._svc.config, forced=True)
        if order is None or order.kind is None:
            self._result.setText(_("It would not understand this."))
        else:
            name = f" → {order.name}" if order.name else ""
            self._result.setText(_("It would run: {0}").format(KINDS[order.kind].name + name))


class AssistantTab(QWidget):
    title = _("Voice assistant")
    icon = "sparkles"

    def __init__(self, service, voice, bus, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.actions = None
        self.svc, self._voice = service, voice
        cfg = service.config

        self._on = Toggle(cfg.enabled)
        self._on.toggled.connect(self._save_on)
        self._pill = Pill("", t.TEXT_3, size=10)
        self._msg = label("", color=t.RED, size=11, wrap=True)
        self._mic = QComboBox()
        self._mic.currentIndexChanged.connect(self._save_mic)
        self._model = QComboBox()
        names = {"tiny": _("Fast"), "base": _("Balanced"), "small": _("Precise")}
        for name, mb in speech.MODELS.items():
            self._model.addItem(f"{names[name]} · {mb} MB", name)
        self._model.setCurrentIndex(max(0, self._model.findData(cfg.model)))
        self._model.currentIndexChanged.connect(self._save_model)
        self._meter = LevelMeter(cfg.mic_threshold)
        self._meter.released.connect(lambda v: self.svc.update(mic_threshold=v))
        voice.level.connect(self._meter.set_level)
        self._sounds = Toggle(cfg.sounds)
        self._sounds.toggled.connect(lambda on: self.svc.update(sounds=on))
        self._wake = QLineEdit(cfg.wake_word)
        self._wake.setMaxLength(30)
        self._wake.editingFinished.connect(self._save_wake)
        self._hotkey = QKeySequenceEdit(QKeySequence(cfg.hotkey))
        self._hotkey.setMaximumSequenceLength(1)
        self._hotkey.editingFinished.connect(self._save_hotkey)

        status = frame("card", vbox(
            hbox(icon_label("sparkles", t.ACCENT_SOFT, 16), label(_("VOICE ASSISTANT"), "sectionTitle"), None,
                 self._pill, self._on, spacing=8),
            label(_("Give orders with your voice. The recognition runs on this computer: it needs no internet after the first download, and the microphone is only used while this is on."),
                  color=t.TEXT_3, size=11, wrap=True),
            label(_("Microphone"), color=t.TEXT_2, size=12), self._mic,
            label(_("Sensitivity"), color=t.TEXT_2, size=12), self._meter,
            label(_("Talk and drag the white marker just below your voice: it only listens when the bar is green."),
                  color=t.TEXT_3, size=11, wrap=True),
            label(_("Recognition quality"), color=t.TEXT_2, size=12), self._model,
            label(_("A bigger one understands better but is slower and downloads more the first time. If it fails to understand you, try “Balanced” or “Precise”."),
                  color=t.TEXT_3, size=11, wrap=True),
            hbox(label(_("Beeps"), color=t.TEXT_2, size=12), None, self._sounds, spacing=8),
            label(_("A high beep when the order worked and a low one when it was not understood. They play on the same output as the text to voice."),
                  color=t.TEXT_3, size=11, wrap=True),
            self._msg,
            spacing=10, margins=(22, 18, 22, 18)))
        activation = frame("card", vbox(
            label(_("HOW TO CALL IT"), "sectionTitle"),
            label(_("Activation word"), color=t.TEXT_2, size=12), self._wake,
            label(_("Say it before each order. Words that sound alike also work. With speakers, the assistant can hear itself: use headphones."),
                  color=t.TEXT_3, size=11, wrap=True),
            label(_("Shortcut (optional)"), color=t.TEXT_2, size=12),
            hbox(self._hotkey, button(_("Clear"), slot=self._clear_hotkey), spacing=8),
            label(_("Press it and say the order without the activation word. Use Ctrl or Win with a key."),
                  color=t.TEXT_3, size=11, wrap=True),
            spacing=10, margins=(22, 18, 22, 18)))
        self._rows = [OrderRow(service, kind, self._open) for kind in KINDS.values()]
        orders = frame("card", vbox(
            label(_("ORDERS"), "sectionTitle"),
            label(_("Choose an order to change its phrases, turn it off or try it."),
                  color=t.TEXT_3, size=11, wrap=True),
            *self._rows, spacing=10, margins=(22, 18, 22, 18)))
        main = QWidget()
        main.setLayout(vbox(scroll_page(vbox(status, activation, orders, None, spacing=16,
                                             margins=(28, 22, 28, 24))), spacing=0))
        self._stack = QStackedWidget()
        self._stack.addWidget(main)
        self._editors = {key: OrderEditor(service, kind, self._back) for key, kind in KINDS.items()}
        for editor in self._editors.values():
            self._stack.addWidget(editor)
        self.setLayout(vbox(self._stack, spacing=0))
        voice.status_changed.connect(self._show_status)
        self._show_status(voice.status)

    # ------------------------------------------------------------- estado
    def _show_status(self, status: str) -> None:
        text, color = _status_text(status)
        self._pill.set(text, color)

    def _fill_mics(self) -> None:
        self._mic.blockSignals(True)
        self._mic.clear()
        self._mic.addItem(_("Choose a microphone"), "")
        for dev_id, name in input_devices():
            self._mic.addItem(name, dev_id)
        self._mic.setCurrentIndex(max(0, self._mic.findData(self.svc.config.mic_device)))
        self._mic.blockSignals(False)

    # ------------------------------------------------------------- acciones
    def _save_on(self, on: bool) -> None:
        if on and not self.svc.config.mic_device:
            self._msg.setText(_("Choose a microphone first."))
            self._on.blockSignals(True)
            self._on.setChecked(False)
            self._on.blockSignals(False)
            return
        self._msg.clear()
        self.svc.update(enabled=on)

    def _save_mic(self) -> None:
        mic = self._mic.currentData()
        if mic is None or mic == self.svc.config.mic_device:
            return
        if not mic and self.svc.config.enabled:  # sin micrófono no puede quedar encendido
            self._on.blockSignals(True)
            self._on.setChecked(False)
            self._on.blockSignals(False)
            self.svc.update(mic_device="", enabled=False)
        else:
            self.svc.update(mic_device=mic)

    def _save_model(self) -> None:
        name = self._model.currentData()
        if name and name != self.svc.config.model:
            self.svc.update(model=name)

    def _save_wake(self) -> None:
        word = self._wake.text().strip() or DEFAULT_WAKE
        self._wake.setText(word)
        if word != self.svc.config.wake_word:
            self.svc.update(wake_word=word)

    def _save_hotkey(self) -> None:
        text = self._hotkey.keySequence().toString()
        if text and parse_hotkey(text) is None:
            self._msg.setText(_("That shortcut is not valid: use Ctrl or Win plus a letter, a number, F1-F12 or Space."))
            self._hotkey.clear()
            text = ""
        else:
            self._msg.clear()
        if text != self.svc.config.hotkey:
            self.svc.update(hotkey=text)

    def _clear_hotkey(self) -> None:
        self._hotkey.clear()
        self._msg.clear()
        self.svc.update(hotkey="")

    def _open(self, key: str) -> None:
        self._stack.setCurrentWidget(self._editors[key])

    def _back(self) -> None:
        self._stack.setCurrentIndex(0)

    def showEvent(self, event) -> None:  # noqa: N802
        self._stack.setCurrentIndex(0)
        self._fill_mics()
        self._voice.set_meter(True)  # el medidor necesita el micrófono abierto
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._voice.set_meter(False)
        super().hideEvent(event)
