"""Fotos de perfil del chat: se piden una vez por usuario, se guardan en disco y se borran a los 30 días.

El mensaje se muestra al momento con las iniciales; los usuarios nuevos se juntan medio segundo y se piden
en grupo (Twitch: ``profile_images``; Kick ya trae la dirección en el mensaje). Si algo falla, se quedan las iniciales.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QImage, QPixmap

from ..bot import download_image
from ..core.models import ChatMessage, Platform
from ..core.util import spawn

log = logging.getLogger(__name__)

SIZE = 80                       # se guarda a 80 px: se ve nítida a 40 px con pantallas de más resolución
MAX_AGE_S = 30 * 24 * 3600      # las fotos guardadas se borran a los 30 días
BATCH_MS = 500                  # los usuarios nuevos se juntan antes de pedirlos
MAX_BATCH = 100                 # lo máximo que Twitch deja pedir de una vez
MAX_MEMORY = 600                # fotos en memoria (las más usadas recientemente)
MAX_PENDING = 2000
PARALLEL = 4
ALLOWED_HOSTS = ("jtvnw.net", "kick.com")   # solo se descargan imágenes de los servidores de Twitch y Kick


def safe_url(url: str) -> bool:
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


class ChatAvatars(QObject):
    updated = Signal()  # llegó alguna foto: hay que repintar el chat

    def __init__(self, platforms: dict, enabled: Callable[[], bool], directory: Path | None, parent=None) -> None:
        super().__init__(parent)
        self._platforms, self._enabled = platforms, enabled
        self._dir = directory           # None = modo prueba: no se escribe nada en disco
        self._memory: OrderedDict[tuple[Platform, str], QPixmap] = OrderedDict()
        self._queue: dict[tuple[Platform, str], str] = {}  # (plataforma, usuario) → dirección ("" = pedirla)
        self._seen: set[tuple[Platform, str]] = set()      # ya pedidos en esta sesión, con o sin éxito
        self._purged = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(BATCH_MS)
        self._timer.timeout.connect(self._flush)

    # ------------------------------------------------------------------ uso
    def pixmap(self, platform: Platform, user_id: str) -> QPixmap | None:
        """La foto ya lista, o ``None`` (entonces se dibujan las iniciales)."""
        key = (platform, user_id)
        pm = self._memory.get(key) if self._enabled() else None
        if pm is not None:
            self._memory.move_to_end(key)
        return pm

    def request(self, msg: ChatMessage) -> None:
        if not self._enabled() or not msg.user_id.isdigit():  # el ID va en un nombre de archivo: solo números
            return
        key = (msg.platform, msg.user_id)
        if key in self._memory or key in self._seen:
            return
        self._seen.add(key)
        cached = self._from_disk(key)
        if cached is not None:
            self._remember(key, cached)
        elif len(self._queue) < MAX_PENDING:
            self._queue[key] = msg.avatar_url
            if not self._timer.isActive():
                self._timer.start()

    # ---------------------------------------------------------------- disco
    def _path(self, key: tuple[Platform, str]) -> Path | None:
        return None if self._dir is None else self._dir / f"{key[0].value}_{key[1]}.png"

    def _from_disk(self, key: tuple[Platform, str]) -> QPixmap | None:
        path = self._path(key)
        try:
            if path is None or time.time() - path.stat().st_mtime > MAX_AGE_S:
                return None
        except OSError:
            return None
        pm = QPixmap(str(path))
        return None if pm.isNull() else pm

    def _purge(self) -> None:
        if self._dir is None:
            return
        limit = time.time() - MAX_AGE_S
        for path in self._dir.glob("*.png"):
            try:
                if path.stat().st_mtime < limit:
                    path.unlink()
            except OSError:
                pass

    def _remember(self, key: tuple[Platform, str], pm: QPixmap) -> None:
        self._memory[key] = pm
        while len(self._memory) > MAX_MEMORY:
            self._memory.popitem(last=False)

    # ----------------------------------------------------------------- red
    def _flush(self) -> None:
        batch, self._queue = self._queue, {}
        if batch:
            spawn(self._fetch(batch))

    async def _fetch(self, batch: dict[tuple[Platform, str], str]) -> None:
        if not self._purged:
            self._purged = True
            await asyncio.get_running_loop().run_in_executor(None, self._purge)
        urls = {key: url for key, url in batch.items() if url}
        to_ask: dict[Platform, list[str]] = {}
        for (platform, user_id), url in batch.items():
            if not url:
                to_ask.setdefault(platform, []).append(user_id)
        for platform, ids in to_ask.items():
            client = self._platforms.get(platform)
            for i in range(0, len(ids), MAX_BATCH):
                try:
                    found = await client.profile_images(ids[i:i + MAX_BATCH]) if client else {}
                except Exception as exc:  # noqa: BLE001 (sin fotos no pasa nada: quedan las iniciales)
                    log.info("%s: no se pudieron pedir las fotos de perfil (%s)", platform.label, type(exc).__name__)
                    continue
                urls.update({(platform, user_id): url for user_id, url in found.items()})
        gate = asyncio.Semaphore(PARALLEL)

        async def one(key: tuple[Platform, str], url: str) -> None:
            async with gate:
                await self._download(key, url)

        await asyncio.gather(*(one(key, url) for key, url in urls.items()))
        self.updated.emit()

    async def _download(self, key: tuple[Platform, str], url: str) -> None:
        if not safe_url(url):
            return
        try:
            data = await download_image(url)
        except Exception as exc:  # noqa: BLE001
            log.debug("Foto de perfil no descargada (%s)", type(exc).__name__)
            return
        image = QImage.fromData(data) if data else QImage()
        if image.isNull():
            return
        image = image.scaled(SIZE, SIZE, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        path = self._path(key)
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                image.save(str(path), "PNG")
            except OSError:
                log.debug("No se pudo guardar la foto de perfil", exc_info=True)
        self._remember(key, QPixmap.fromImage(image))
