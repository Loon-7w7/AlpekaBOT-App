"""Interfaz común que implementa cada plataforma (Twitch, Kick)."""

from __future__ import annotations

import asyncio
import logging
import webbrowser
from abc import ABC, abstractmethod
from datetime import datetime

from ..core.event_bus import EventBus
from ..core.models import Category, ConnectionState, Platform, Reward, ScheduleSegment, StreamInfo
from ..i18n import _

log = logging.getLogger(__name__)


class PlatformError(Exception):
    """Error con un mensaje apto para mostrar al usuario."""


async def open_in_browser(url: str) -> None:
    """Abre una URL en el navegador SIN bloquear ni reentrar en el hilo de Qt.

    En Windows, webbrowser.open() usa ShellExecute, que procesa mensajes de Windows
    mientras abre el navegador. Llamado desde una tarea asyncio en el hilo de Qt
    (qasync), eso ejecuta otras tareas dentro de la actual y Python lanza
    "RuntimeError: Cannot enter into task ... while another task is being executed".
    Por eso se ejecuta en un hilo aparte.
    """
    await asyncio.get_running_loop().run_in_executor(None, webbrowser.open, url)


class PlatformClient(ABC):
    platform: Platform

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._state = ConnectionState.DISCONNECTED
        self.stream_info = StreamInfo(self.platform)

    @property
    def state(self) -> ConnectionState:
        return self._state

    @property
    def is_configured(self) -> bool:
        """False si el usuario no ha configurado esta plataforma (se omite al conectar)."""
        return True

    @property
    def bot_user_id(self) -> str | None:
        """ID de la cuenta del bot (para ignorar sus propios mensajes)."""
        return None

    @property
    def channel_name(self) -> str:
        """Nombre del canal donde trabaja el bot."""
        return ""

    @property
    def channel_url(self) -> str:
        """Enlace público al canal del streamer ('' si aún no se conoce)."""
        return ""

    @property
    def stream_image_url(self) -> str:
        """Imagen en vivo del directo ('' si no está en directo o la red no la da)."""
        return ""

    def _set_stream(self, info: StreamInfo) -> None:
        if info != self.stream_info:
            if info.is_live != self.stream_info.is_live:
                log.info("%s: %s", self.platform.label, "EN DIRECTO" if info.is_live else "fuera de directo")
            self.stream_info = info
            self._bus.stream_status.emit(info)

    @property
    def is_connected(self) -> bool:
        return self._state is ConnectionState.CONNECTED

    def _set_state(self, state: ConnectionState, detail: str = "") -> None:
        self._state = state
        log.info("%s: %s %s", self.platform.label, state.label, detail)
        self._bus.connection_state.emit(self.platform, state, detail)

    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    @abstractmethod
    async def send_message(self, text: str, reply_to_id: str | None = None) -> None: ...

    # ------------------------------------------------------------ moderación
    # Las plataformas que lo soporten las sobrescriben. Lanzan PlatformError con
    # un mensaje apto para el usuario.
    async def delete_message(self, message_id: str) -> None:
        raise PlatformError(_("{0} cannot delete messages").format(self.platform.label))

    async def timeout_user(self, user_id: str, seconds: int, reason: str = "") -> None:
        raise PlatformError(_("{0} cannot mute people").format(self.platform.label))

    async def ban_user(self, user_id: str, reason: str = "") -> None:
        raise PlatformError(_("{0} cannot block people").format(self.platform.label))

    async def unban_user(self, user_id: str) -> None:
        raise PlatformError(_("{0} cannot unblock people").format(self.platform.label))

    async def lookup_user(self, login: str) -> tuple[str, str] | None:
        """Busca un usuario por su nombre: (user_id, nombre visible) o None si no existe."""
        return None

    async def profile_image_url(self) -> str | None:
        """URL de la foto de perfil de la cuenta del streamer, o ``None`` si no se conoce."""
        return None

    async def profile_images(self, user_ids: list[str]) -> dict[str, str]:
        """Fotos de perfil de varios usuarios a la vez: {id: dirección}. Vacío si la plataforma no lo permite."""
        return {}

    # -------------------------------------------- título y categoría
    async def refresh_stream(self) -> None:
        """Vuelve a consultar el estado del directo (``stream_info``). Errores: ``PlatformError``."""

    async def search_categories(self, query: str, limit: int = 10) -> list[Category]:
        """Categorías cuyo nombre se parece a ``query`` (la más parecida primero)."""
        raise PlatformError(_("{0} cannot search categories").format(self.platform.label))

    async def update_stream(self, title: str | None = None, category: Category | None = None) -> None:
        """Cambia el título y/o la categoría del canal (con la cuenta del streamer)."""
        raise PlatformError(_("{0} cannot change the title or category").format(self.platform.label))

    async def schedule_list(self, start: datetime | None = None) -> list[ScheduleSegment]:
        """Streams del horario del canal desde ``start`` (por defecto, los próximos). Errores: ``PlatformError``."""
        raise PlatformError(_("{0} has no stream schedule here").format(self.platform.label))

    async def create_clip(self) -> str:
        """Crea un clip del directo y devuelve su enlace. Errores: ``PlatformError``."""
        raise PlatformError(_("{0} cannot make clips from bots").format(self.platform.label))

    # -------------------------------------------------- premios (fase 7)
    async def list_rewards(self) -> list[Reward]:
        """Premios de puntos de canal del streamer (``managed`` lo rellena quien llama)."""
        raise PlatformError(_("{0} has no rewards").format(self.platform.label))

    async def create_reward(self, title: str, cost: int, prompt: str = "", input_required: bool = False) -> Reward:
        raise PlatformError(_("{0} cannot create rewards").format(self.platform.label))

    async def delete_reward(self, reward_id: str) -> None:
        raise PlatformError(_("{0} cannot delete rewards").format(self.platform.label))

    async def complete_redemption(self, reward_id: str, redemption_id: str, refund: bool) -> None:
        """Marca un canje como hecho o lo cancela devolviendo los puntos (solo premios de la app)."""
        raise PlatformError(_("{0} cannot manage redeems").format(self.platform.label))
