"""Pitidos del asistente de voz: uno al lograr la orden y otro al no entenderla (tonos hechos aquí, sin archivos)."""

from __future__ import annotations

import io
import math
import struct
import wave

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

from .tts_player import device_id

RATE = 22050
VOLUME = 0.5
# (frecuencia en Hz, duración en ms) de cada nota
TONES = {
    "ok": [(660, 90), (880, 130)],      # sube: «hecho»
    "error": [(330, 160), (247, 220)],  # baja: «no entendí»
}


def make_wav(notes: list[tuple[int, int]]) -> bytes:
    frames = bytearray()
    for freq, ms in notes:
        n = RATE * ms // 1000
        for i in range(n):
            fade = min(1.0, i / 200, (n - i) / 400)  # entrada y salida suaves: sin chasquidos
            frames += struct.pack("<h", int(12000 * fade * math.sin(2 * math.pi * freq * i / RATE)))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))
    return out.getvalue()


class AssistantSounds(QObject):
    """``device`` devuelve el id de la salida (la del TTS); vacío = la predeterminada de Windows."""

    def __init__(self, device=lambda: "", parent=None) -> None:
        super().__init__(parent)
        self._device = device
        self._wavs = {kind: make_wav(notes) for kind, notes in TONES.items()}
        self._output = QAudioOutput(self)
        self._output.setVolume(VOLUME)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._output)
        self._buffer: QBuffer | None = None

    def play(self, kind: str) -> None:
        wav = self._wavs.get(kind)
        if wav is None:
            return
        wanted = self._device()
        chosen = next((d for d in QMediaDevices.audioOutputs() if device_id(d) == wanted), None) if wanted else None
        self._output.setDevice(chosen or QMediaDevices.defaultAudioOutput())
        self._player.stop()
        if self._buffer is not None:
            self._buffer.deleteLater()
        self._buffer = QBuffer(self)
        self._buffer.setData(QByteArray(wav))
        self._buffer.open(QIODevice.ReadOnly)
        self._player.setSourceDevice(self._buffer, QUrl("cue.wav"))
        self._player.play()
