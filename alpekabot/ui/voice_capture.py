"""Asistente de voz: escucha el micrófono, corta cada frase, la transcribe (Whisper local) y la pasa a ``AssistantService``."""

from __future__ import annotations

import logging
import time
from collections import deque

from PySide6.QtCore import QObject, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices

from .. import i18n
from ..core.util import spawn
from ..features.assistant import GAME_HINTS, AssistantService
from ..i18n import _
from ..integrations import speech
from .hotkey import GlobalHotkey
from .tts_player import device_id
from .voice_detector import SAMPLE_RATE, level_of

log = logging.getLogger(__name__)

VAD_LEVEL = 10       # volumen (0-100, el mismo de voice_detector) desde el que hay voz
END_SILENCE_S = 0.8  # silencio que cierra la frase
PREROLL_S = 0.4      # se guarda lo anterior al primer sonido para no cortar la primera sílaba
MIN_UTTERANCE_S = 0.5
MAX_UTTERANCE_S = 12
ARMED_S = 8          # tras pulsar el atajo, tiempo para empezar a hablar


class UtteranceRecorder(QObject):
    """Abre el micrófono y emite cada frase como PCM de 16 bits a 16 kHz mono."""

    utterance = Signal(bytes, bool)  # (audio, se pulsó el atajo: no hace falta palabra de activación)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._source: QAudioSource | None = None
        self._io = None
        self._device = ""
        self._preroll: deque[bytes] = deque()
        self._preroll_bytes = 0
        self._reset()
        self._armed_until = 0.0

    def _reset(self) -> None:
        self._buf: bytearray | None = None
        self._silent = 0.0  # segundos de silencio al final de la frase

    def arm(self) -> None:
        self._armed_until = time.monotonic() + ARMED_S

    def set_device(self, wanted: str) -> None:
        if wanted == self._device:
            return
        self._close()
        if wanted:
            self._open(wanted)

    def _open(self, wanted: str) -> None:
        device = next((d for d in QMediaDevices.audioInputs() if device_id(d) == wanted), None)
        self._device = wanted  # también si falla: no se reintenta en cada cambio de ajustes
        if device is None:
            log.warning("Asistente: el micrófono elegido no está disponible")
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(SAMPLE_RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.Int16)
        self._source = QAudioSource(device, fmt, self)
        self._io = self._source.start()
        if self._io is None:
            log.warning("Asistente: no se pudo abrir el micrófono")
            return
        self._io.readyRead.connect(self._on_data)

    def _close(self) -> None:
        if self._source is not None:
            self._source.stop()
            self._source.deleteLater()
        self._source = self._io = None
        self._device = ""
        self._preroll.clear()
        self._preroll_bytes = 0
        self._reset()

    def _on_data(self) -> None:
        if self._io is None:
            return
        chunk = bytes(self._io.readAll())
        if not chunk:
            return
        seconds = len(chunk) / 2 / SAMPLE_RATE
        loud = level_of(chunk) >= VAD_LEVEL
        if self._buf is None:
            self._preroll.append(chunk)
            self._preroll_bytes += len(chunk)
            while self._preroll_bytes > PREROLL_S * SAMPLE_RATE * 2 and len(self._preroll) > 1:
                self._preroll_bytes -= len(self._preroll.popleft())
            if loud:
                self._buf = bytearray(b"".join(self._preroll))
                self._preroll.clear()
                self._preroll_bytes = 0
                self._silent = 0.0
            return
        self._buf += chunk
        self._silent = 0.0 if loud else self._silent + seconds
        length = len(self._buf) / 2 / SAMPLE_RATE
        if self._silent >= END_SILENCE_S or length >= MAX_UTTERANCE_S:
            audio, self._buf = bytes(self._buf), None
            if length - self._silent >= MIN_UTTERANCE_S:  # sin contar el silencio final: un golpe no es una frase
                forced = time.monotonic() < self._armed_until
                self._armed_until = 0.0
                self.utterance.emit(audio, forced)


class VoiceAssistant(QObject):
    """Une micrófono, Whisper y las órdenes. Se mantiene al día con ``bus.assistant_changed``."""

    status_changed = Signal(str)  # off | downloading | loading | listening | error

    def __init__(self, service: AssistantService, bus, is_muted=lambda: False, parent=None) -> None:
        super().__init__(parent)
        self.service, self.bus = service, bus
        self._is_muted = is_muted  # p. ej. mientras suena el TTS: el audio propio no debe dar órdenes
        self.status = "off"
        self._ready = False
        self._preparing = False
        self._busy = False
        self._transcriber = speech.Transcriber()
        self._recorder = UtteranceRecorder(self)
        self._recorder.utterance.connect(self._on_utterance)
        self._hotkey = GlobalHotkey(self)
        self._hotkey.pressed.connect(self._on_hotkey)
        bus.assistant_changed.connect(self.sync)

    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self.status_changed.emit(status)

    def sync(self) -> None:
        cfg = self.service.config
        if not (cfg.enabled and cfg.mic_device):
            self._recorder.set_device("")
            self._hotkey.set("")
            self._set_status("off")
            return
        if not speech.is_installed():
            self._fail(_("The voice recognition is not installed."))
            return
        if not self._ready:
            if not self._preparing:
                self._preparing = True
                spawn(self._prepare())
            return
        self._recorder.set_device(cfg.mic_device)
        if not self._hotkey.set(cfg.hotkey):
            self.bus.assistant_event.emit(_("The shortcut {0} could not be used. Try another one.").format(cfg.hotkey), "error")
        self._set_status("listening")

    async def _prepare(self) -> None:
        self._set_status("loading" if speech.is_downloaded() else "downloading")
        try:
            await self._transcriber.prepare()
        except speech.SpeechError as exc:
            self._preparing = False
            self._fail(str(exc))
            return
        self._preparing = False
        self._ready = True
        self.sync()

    def _fail(self, text: str) -> None:
        self._set_status("error")
        self.bus.assistant_event.emit(text, "error")

    def _on_hotkey(self) -> None:
        self._recorder.arm()
        self.bus.assistant_event.emit(_("Listening… say the order."), "info")

    def _on_utterance(self, pcm: bytes, forced: bool) -> None:
        if not self._busy and not self._is_muted():  # si aún se está procesando la anterior, esta se descarta
            self._busy = True
            spawn(self._process(pcm, forced))

    async def _process(self, pcm: bytes, forced: bool) -> None:
        try:
            # Solo nombres de juegos: si el prompt llevara la palabra de activación o las frases de las órdenes,
            # Whisper las repetiría con ruido y el asistente se daría órdenes a sí mismo
            text = await self._transcriber.transcribe(pcm, i18n.current(), ", ".join(GAME_HINTS))
            log.debug("Asistente: oí «%s»", text)  # solo a DEBUG: es todo lo que se dice cerca del micrófono
            if text:
                await self.service.handle(text, forced)
        except speech.SpeechError as exc:
            self._fail(str(exc))
        finally:
            self._busy = False

    def close(self) -> None:
        self._recorder.set_device("")
        self._hotkey.close()
        self._transcriber.shutdown()
