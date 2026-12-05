"""Reconocimiento de voz local con Whisper (``faster-whisper``, solo CPU).

La transcripción corre en un PROCESO aparte con tiempo máximo: si el modelo falla o la CPU no lo soporta,
el bot sigue funcionando. El modelo (~75 MB) no va en el instalador: se descarga al activar el asistente
a ``<datos>/models``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from ..i18n import _
from ..paths import DATA_DIR

log = logging.getLogger(__name__)

# Modelos de Whisper: más grande = entiende mejor pero tarda más y pesa más (tamaño aproximado de la descarga)
MODELS = {"tiny": 75, "base": 145, "small": 465}
DEFAULT_MODEL = "base"
MODELS_DIR = DATA_DIR / "models"
TRANSCRIBE_TIMEOUT_S = 60
DOWNLOAD_TIMEOUT_S = 900


class SpeechError(Exception):
    """Mensaje apto para el usuario."""


_models: dict = {}  # solo existe dentro del proceso de trabajo (uno por tamaño)


def _init_worker() -> None:
    # Empaquetada y sin consola no hay stdout/stderr y la descarga (tqdm) falla al escribir
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w"))


def _load(name: str):
    if name not in _models:
        from faster_whisper import WhisperModel

        _models.clear()  # solo uno a la vez: cada modelo ocupa memoria
        threads = max(1, min(2, (os.cpu_count() or 2) // 2))  # poco: es un asistente, no debe frenar el directo
        _models[name] = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=threads,
                                     download_root=str(MODELS_DIR))
    return _models[name]


def _prepare(name: str) -> bool:
    _load(name)
    return True


def _transcribe(name: str, pcm: bytes, language: str | None, prompt: str) -> str:
    import numpy as np

    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    segments, _info = _load(name).transcribe(audio, language=language, beam_size=1, condition_on_previous_text=False,
                                         initial_prompt=prompt or None)
    return " ".join(s.text.strip() for s in segments).strip()


def is_installed() -> bool:
    """La librería está (va en el instalador)."""
    try:
        import importlib.util

        return importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        return False


def is_downloaded(name: str) -> bool:
    return any(MODELS_DIR.glob(f"models--*faster-whisper-{name}/snapshots/*/model.bin"))


class Transcriber:
    def __init__(self) -> None:
        self._pool: ProcessPoolExecutor | None = None

    def _executor(self) -> ProcessPoolExecutor:
        if self._pool is None:
            self._pool = ProcessPoolExecutor(max_workers=1, initializer=_init_worker)
        return self._pool

    async def _run(self, timeout: float, fn, *args):
        loop = asyncio.get_running_loop()
        try:
            return await asyncio.wait_for(loop.run_in_executor(self._executor(), fn, *args), timeout)
        except asyncio.TimeoutError:
            self.shutdown()  # un proceso colgado se descarta
            raise SpeechError(_("The speech recognition took too long.")) from None
        except BrokenProcessPool:
            self.shutdown()
            raise SpeechError(_("The speech recognition stopped working. Try turning the assistant off and on.")) from None
        except Exception as exc:
            self.shutdown()
            raise SpeechError(_("The speech recognition failed ({0}).").format(type(exc).__name__)) from None

    async def prepare(self, name: str) -> None:
        """Descarga (si falta) y carga el modelo. Tarda un rato la primera vez."""
        await self._run(DOWNLOAD_TIMEOUT_S, _prepare, name)

    async def transcribe(self, name: str, pcm: bytes, language: str | None, prompt: str = "") -> str:
        return await self._run(TRANSCRIBE_TIMEOUT_S, _transcribe, name, pcm, language, prompt)

    def shutdown(self) -> None:
        pool, self._pool = self._pool, None
        if pool is not None:
            workers = list(getattr(pool, "_processes", {}).values())
            pool.shutdown(wait=False, cancel_futures=True)
            for proc in workers:  # un proceso colgado o a medio descargar no debe sobrevivir ni frenar el cierre
                proc.terminate()
