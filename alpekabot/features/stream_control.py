"""Título y categoría del directo: comandos !title y !game y la página «Directo».

Reglas acordadas con el usuario:
- Ver el título o la categoría (sin texto): cualquiera. Cambiarlos: moderadores o el streamer.
- Sin prefijo se cambian en todas las plataformas conectadas; ``!title twitch …`` o
  ``!game kick …`` cambian solo esa.
- ``!game`` usa la coincidencia exacta si existe y si no la primera de la búsqueda,
  y dice en el chat cuál puso.
- Los comandos solo cambian las plataformas que están en directo (``live_only``); la
  página «Directo» no lo exige, para poder preparar el directo antes de empezar.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from PySide6.QtCore import QLocale

from .. import i18n
from ..i18n import _
from ..config import CommandsConfig
from ..core.models import Category, ChatMessage, Permission, Platform
from ..platforms.base import PlatformClient, PlatformError

if TYPE_CHECKING:
    from .commands import CommandService

log = logging.getLogger(__name__)

TITLE_COMMAND = "title"
GAME_COMMAND = "game"
CLIP_COMMAND = "clip"
SCHEDULE_COMMAND = "schedule"
SCHEDULE_IN_CHAT = 3  # streams que cita !schedule
CLIP_COOLDOWN_S = 30  # entre clips (global, para todos)
CHANGE_PERMISSION = Permission.MODERATOR
SEARCH_LIMIT = 10
REFRESH_TIMEOUT_S = 5  # máximo para volver a consultar si una plataforma está en directo

# resultado por plataforma: None = bien, texto = motivo del fallo
Results = dict[Platform, str | None]


def best_category(query: str, found: list[Category]) -> Category | None:
    """La coincidencia exacta (sin mayúsculas) si existe; si no, la primera de la búsqueda."""
    q = query.strip().casefold()
    for c in found:
        if c.name.casefold() == q:
            return c
    return found[0] if found else None


def _names(platforms) -> str:
    return _(" and ").join(p.label for p in platforms)


class StreamControl:
    def __init__(self, platforms: Mapping[Platform, PlatformClient], clock=time.monotonic,
                 config: CommandsConfig | None = None, save_config: Callable[[], None] = lambda: None,
                 on_clip: Callable[[Platform, str], None] = lambda _p, _url: None) -> None:
        self._platforms = platforms
        self._on_clip = on_clip
        self._clock = clock
        self._config = config if config is not None else CommandsConfig()  # clip_permission
        self._save_config = save_config
        self._commands: "CommandService | None" = None
        self._clip_last: float | None = None  # cooldown global de !clip
        self._clip_busy = False

    # ------------------------------------------------------------ consulta
    def connected(self) -> list[Platform]:
        return [p for p, c in self._platforms.items() if c.is_connected]

    async def search(self, platform: Platform, query: str, limit: int = SEARCH_LIMIT) -> list[Category]:
        return await self._client(platform).search_categories(query, limit)

    def _client(self, platform: Platform) -> PlatformClient:
        client = self._platforms.get(platform)
        if client is None or not client.is_connected:
            raise PlatformError(_("{0} is not connected").format(platform.label))
        return client

    # ------------------------------------------------------------- cambios
    async def set_title(self, title: str, platforms, live_only: bool = False) -> Results:
        title = title.strip()

        async def one(p: Platform) -> None:
            await self._client(p).update_stream(title=title)

        return await self._run(platforms, one, _("the title"), live_only)

    async def set_category(self, query: str, platforms,
                           live_only: bool = False) -> tuple[Results, dict[Platform, Category]]:
        """Busca la categoría en cada plataforma y la aplica. Devuelve (resultados, categoría puesta)."""
        applied: dict[Platform, Category] = {}

        async def one(p: Platform) -> None:
            client = self._client(p)
            cat = best_category(query, await client.search_categories(query, SEARCH_LIMIT))
            if cat is None:
                raise PlatformError(_("I could not find the category “{0}”").format(query.strip()))
            await client.update_stream(category=cat)
            applied[p] = cat

        return await self._run(platforms, one, _("the category"), live_only), applied

    async def _require_live(self, p: Platform) -> None:
        """Error si la plataforma no está en directo. Antes de rechazar vuelve a consultar,
        porque el estado guardado puede ir hasta un minuto atrasado."""
        client = self._client(p)
        if client.stream_info.is_live:
            return
        try:
            await asyncio.wait_for(client.refresh_stream(), REFRESH_TIMEOUT_S)
        except (PlatformError, asyncio.TimeoutError):
            raise PlatformError(_("I could not check if it is live")) from None
        if not client.stream_info.is_live:
            raise PlatformError(_("it is not live"))

    async def _run(self, platforms, fn, what: str, live_only: bool = False) -> Results:
        """Aplica ``fn`` en cada plataforma a la vez. ``live_only``: solo en las que están en directo."""
        targets = list(dict.fromkeys(platforms))

        async def guarded(p: Platform) -> str | None:
            try:
                if live_only:
                    await self._require_live(p)
                await fn(p)
            except PlatformError as exc:
                log.warning("%s: no se pudo cambiar %s: %s", p.label, what, exc)
                return str(exc)
            except Exception:
                log.exception("%s: error cambiando %s", p.label, what)
                return _("unexpected error (see the console)")
            log.info("%s: %s cambiado", p.label, what)
            return None

        errors = await asyncio.gather(*(guarded(p) for p in targets))
        return dict(zip(targets, errors))

    # ------------------------------------------------------------ comandos
    def register_commands(self, commands: "CommandService") -> None:
        # Permiso «Todos»: cualquiera puede VER; el permiso para cambiar se mira dentro
        commands.register(TITLE_COMMAND, self._cmd_title)
        commands.register(GAME_COMMAND, self._cmd_game)
        self._commands = commands
        commands.register(CLIP_COMMAND, self._cmd_clip, self.clip_permission)
        commands.register(SCHEDULE_COMMAND, self._cmd_schedule)

    @property
    def clip_permission(self) -> Permission:
        """Quién puede usar !clip (se elige en la página «Directo»)."""
        try:
            return Permission(self._config.clip_permission)
        except ValueError:  # config.json editado a mano
            return Permission.EVERYONE

    def set_clip_permission(self, permission: Permission) -> None:
        self._config.clip_permission = int(permission)
        self._save_config()
        if self._commands is not None:
            self._commands.register(CLIP_COMMAND, self._cmd_clip, permission)

    async def make_clip(self, p: Platform) -> str | None:
        """Clip del directo de ``p`` (solo en directo, cooldown global). Devuelve el enlace, o None si está en
        cooldown. Lanza PlatformError con un mensaje para el usuario."""
        if self._clip_busy or (self._clip_last is not None and self._clock() - self._clip_last < CLIP_COOLDOWN_S):
            return None
        self._clip_busy = True
        try:
            await self._require_live(p)
            url = await self._client(p).create_clip()
        except PlatformError as exc:
            log.warning("%s: no se pudo crear el clip: %s", p.label, exc)
            raise
        finally:
            self._clip_busy = False
        self._clip_last = self._clock()  # el cooldown solo corre tras un clip creado
        self._on_clip(p, url)
        return url

    async def _cmd_clip(self, msg: ChatMessage, _args: list[str]) -> str | None:
        """Clip del directo de la plataforma donde se escribe; solo en directo. Cooldown global."""
        at = f"@{msg.user_name}"
        try:
            url = await self.make_clip(msg.platform)
        except PlatformError as exc:
            return _("{0} The clip could not be made: {1}").format(at, exc)
        return None if url is None else _("{0} Clip created: {1}").format(at, url)  # cooldown: en silencio

    async def _cmd_schedule(self, _msg: ChatMessage, _args: list[str]) -> str | None:
        """Los próximos streams del calendario de Twitch (se muestra igual en Twitch y en Kick)."""
        try:
            segments = await self._client(Platform.TWITCH).schedule_list()
        except PlatformError:
            return _("The stream schedule is not available right now.")
        now = datetime.now(timezone.utc)
        coming = sorted((s for s in segments if not s.canceled and (s.end or s.start) > now), key=lambda s: s.start)
        if not coming:
            return _("There are no streams planned yet.")
        return _("Next streams: {0}").format(" · ".join(
            f"{when_text(s.start)}" + (f" {s.title}" if s.title else "") + (f" ({s.category})" if s.category else "")
            for s in coming[:SCHEDULE_IN_CHAT]))

    def _targets(self, msg: ChatMessage, args: list[str]) -> tuple[list[Platform], list[str], str | None]:
        """(plataformas, argumentos sin el prefijo, error). Sin prefijo = todas las conectadas."""
        if args:
            chosen = next((p for p in Platform if p.value == args[0].lower()), None)
            if chosen is not None:
                client = self._platforms.get(chosen)
                if client is None or not client.is_connected:
                    return [], args[1:], _("{0} is not connected.").format(chosen.label)
                return [chosen], args[1:], None
        return self.connected() or [msg.platform], args, None

    def _shown(self, targets: list[Platform], msg: ChatMessage) -> Platform:
        """Plataforma que se muestra al consultar: la del prefijo o donde se escribió."""
        return targets[0] if len(targets) == 1 else msg.platform

    async def _cmd_title(self, msg: ChatMessage, args: list[str]) -> str | None:
        targets, rest, error = self._targets(msg, args)
        if error:
            return error
        if not rest:
            p = self._shown(targets, msg)
            title = self._platforms[p].stream_info.title
            return _("Title on {0}: {1}").format(p.label, title) if title else _("{0} has no title.").format(p.label)
        if msg.permission < CHANGE_PERMISSION:
            return None
        results = await self.set_title(" ".join(rest), targets, live_only=True)
        return self._summary(results, _("Title changed on {0}.").format(_names((p for p, e in results.items() if not e))))

    async def _cmd_game(self, msg: ChatMessage, args: list[str]) -> str | None:
        targets, rest, error = self._targets(msg, args)
        if error:
            return error
        if not rest:
            p = self._shown(targets, msg)
            game = self._platforms[p].stream_info.game
            return _("Category on {0}: {1}").format(p.label, game) if game else _("{0} has no category.").format(p.label)
        if msg.permission < CHANGE_PERMISSION:
            return None
        results, applied = await self.set_category(" ".join(rest), targets, live_only=True)
        return self._summary(results, category_text(applied))

    @staticmethod
    def _summary(results: Results, ok_text: str) -> str:
        failed = [f"{p.label}: {e}" for p, e in results.items() if e]
        if len(failed) == len(results):
            return _("Could not change it. ") + " · ".join(failed)
        return ok_text + ("" if not failed else _(" Could not do it on ") + " · ".join(failed))


def utc_offset_text(moment: datetime) -> str:
    offset = moment.astimezone().strftime("%z")
    return f"UTC{offset[:3]}:{offset[3:]}"


def when_text(moment: datetime, with_offset: bool = True) -> str:
    """«vie 18 dic 20:00 (UTC-06:00)» en la hora del PC y el idioma de la app."""
    text = QLocale(i18n.current()).toString(moment.astimezone(), "ddd d MMM HH:mm")
    return f"{text} ({utc_offset_text(moment)})" if with_offset else text


def category_text(applied: dict[Platform, Category]) -> str:
    """«Categoría: Minecraft (Twitch y Kick).» o, si el nombre difiere, una por plataforma."""
    names = {c.name for c in applied.values()}
    if len(names) == 1:
        return _("Category: {0} ({1}).").format(names.pop(), _names(applied))
    return _("Category: ") + " · ".join(f"{c.name} ({p.label})" for p, c in applied.items()) + "."
