"""Detecta cuándo habla el streamer (volumen del micrófono) para pausar el TTS. Sin reconocimiento de voz."""

from __future__ import annotations

import logging
import time
from array import array

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices

from .tts_player import device_id

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
LEVEL_GAIN = 400  # nivel 100 = un cuarto del máximo digital; la voz normal queda entre 10 y 60


def input_devices() -> list[tuple[str, str]]:
    """Micrófonos de Windows: [(id, nombre)]."""
    return [(device_id(d), d.description()) for d in QMediaDevices.audioInputs()]


def level_of(pcm: bytes) -> int:
    """Volumen (RMS) de un bloque de muestras de 16 bits, de 0 a 100."""
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if not samples:
        return 0
    rms = (sum(s * s for s in samples) / len(samples)) ** 0.5
    return min(100, int(rms / 32768 * LEVEL_GAIN))


class SpeechGate:
    """Habla = hubo volumen alto hace menos de ``hold_s`` segundos."""

    def __init__(self) -> None:
        self._last: float | None = None

    def feed(self, loud: bool, now: float, hold_s: float) -> bool:
        if loud:
            self._last = now
        return self._last is not None and now - self._last < hold_s


class VoiceDetector(QObject):
    """Abre el micrófono solo si hace falta (función activa o medidor a la vista) y avisa a ``TtsService``."""

    level = Signal(int)

    def __init__(self, service, parent=None) -> None:
        super().__init__(parent)
        self._svc = service
        self._gate = SpeechGate()
        self._source: QAudioSource | None = None
        self._io = None
        self._open_id = ""
        self._meter = False
        self._failed = ""  # micrófono que no se pudo abrir: no se reintenta hasta que cambie
        self._last_data = 0.0
        # Si el micrófono deja de dar datos (desconectado) con «hablando» puesto, el TTS no se queda en pausa
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(500)
        self._watchdog.timeout.connect(self._check_alive)
        service.bus.tts_changed.connect(self.sync)

    def set_meter(self, on: bool) -> None:
        self._meter = on
        self.sync()

    def sync(self) -> None:
        cfg = self._svc.config
        wanted = cfg.mic_device if ((cfg.enabled and cfg.pause_on_voice) or self._meter) else ""
        if wanted != self._failed:
            self._failed = ""
        if wanted != self._open_id and wanted != self._failed:
            self._close()
            if wanted:
                self._open(wanted)
        if not (cfg.enabled and cfg.pause_on_voice):
            self._svc.set_talking(False)

    def _open(self, wanted: str) -> None:
        device = next((d for d in QMediaDevices.audioInputs() if device_id(d) == wanted), None)
        if device is None:
            log.warning("TTS: el micrófono elegido no está disponible")
            self._failed = wanted
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(SAMPLE_RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.Int16)
        self._source = QAudioSource(device, fmt, self)
        self._io = self._source.start()
        self._open_id = wanted
        self._gate = SpeechGate()
        self._last_data = time.monotonic()
        self._watchdog.start()
        if self._io is None:
            log.warning("TTS: no se pudo abrir el micrófono")
            self._close()
            self._failed = wanted
            return
        self._io.readyRead.connect(self._on_data)

    def _close(self) -> None:
        self._watchdog.stop()
        if self._source is not None:
            self._source.stop()
            self._source.deleteLater()
        self._source = self._io = None
        self._open_id = ""
        self._svc.set_talking(False)
        self.level.emit(0)

    def _check_alive(self) -> None:
        if time.monotonic() - self._last_data > 1.0:
            log.warning("TTS: el micrófono dejó de dar audio")
            self._close()

    def _on_data(self) -> None:
        if self._io is None:
            return
        self._last_data = time.monotonic()
        level = level_of(bytes(self._io.readAll()))
        self.level.emit(level)
        cfg = self._svc.config
        if cfg.enabled and cfg.pause_on_voice:
            talking = self._gate.feed(level >= cfg.mic_threshold, time.monotonic(), cfg.mic_silence_ms / 1000)
            self._svc.set_talking(talking)
