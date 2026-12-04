"""Comandos personalizados del chat (``!nombre``) y comandos de gestión para mods."""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Awaitable, Callable

from ..core.util import spawn
from ..core.event_bus import EventBus
from ..core.models import (
    ALL_PLATFORMS,
    ChatMessage,
    Permission,
    Platform,
    platforms_from_str,
    platforms_to_str,
)
from ..platforms.base import PlatformError
from ..storage.database import Database, utc_now_iso
from ..i18n import _
from .variables import Fetcher, RenderContext, render

if TYPE_CHECKING:
    from ..bot import AlpekaBot

log = logging.getLogger(__name__)

PREFIX = "!"
MAX_REPLY_LEN = 500
_NAME_RE = re.compile(r"^[\wáéíóúüñ]{1,32}$", re.IGNORECASE)

# Nombres de comandos internos (gestión, canciones...): no se pueden usar para comandos personalizados.
# Se rellena al registrar handlers en CommandService.register().
RESERVED_NAMES: set[str] = {"addcmd", "editcmd", "delcmd"}

# Handler de un comando interno: (mensaje, argumentos) -> respuesta o None
BuiltinHandler = Callable[[ChatMessage, list[str]], Awaitable[str | None]]


@dataclass(frozen=True)
class Command:
    name: str
    response: str
    permission: Permission = Permission.EVERYONE
    cooldown_s: int = 5
    platforms: frozenset[Platform] = ALL_PLATFORMS
    enabled: bool = True
    use_count: int = 0
    id: int | None = None
    aliases: tuple[str, ...] = ()


MAX_ALIASES = 5


def is_valid_name(name: str) -> bool:
    return bool(_NAME_RE.match(name))


def normalize_alias(raw: str) -> str:
    """'!Cola' -> 'cola'. Lanza ValueError con un mensaje para el usuario."""
    alias = raw.strip().lstrip(PREFIX).lower()
    if not _NAME_RE.match(alias):
        raise ValueError(_("Not a valid other name: “{0}”. Only letters, numbers and _ (max 32).").format(raw.strip()))
    return alias


def parse_aliases(text: str) -> list[str]:
    """'cola, !fila' -> ['cola', 'fila'] (sin repetidos, en minúsculas). Lanza ValueError."""
    out: list[str] = []
    for part in text.replace(";", ",").replace(" ", ",").split(","):
        if part.strip():
            alias = normalize_alias(part)
            if alias not in out:
                out.append(alias)
    if len(out) > MAX_ALIASES:
        raise ValueError(_("At most {0} other names per command.").format(MAX_ALIASES))
    return out


def normalize_name(raw: str) -> str:
    """'!Hola' -> 'hola'. Lanza ValueError con un mensaje para el usuario."""
    name = raw.strip().lstrip(PREFIX).lower()
    if not _NAME_RE.match(name):
        raise ValueError(_("The name can only have letters, numbers and _ (max 32)."))
    if name in RESERVED_NAMES:
        raise ValueError(_("!{0} is a built-in command and cannot be used.").format(name))
    return name


# ------------------------------------------------------------- repositorio
class CommandRepository:
    def __init__(self, db: Database, bus: EventBus) -> None:
        self._db = db
        self._bus = bus

    @staticmethod
    def _from_row(r) -> Command:
        return Command(
            id=r["id"],
            name=r["name"],
            response=r["response"],
            permission=Permission(r["permission"]),
            cooldown_s=r["cooldown_s"],
            platforms=platforms_from_str(r["platforms"]),
            enabled=bool(r["enabled"]),
            use_count=r["use_count"],
            aliases=tuple(a for a in r["aliases"].split(",") if a),
        )

    def list_all(self) -> list[Command]:
        rows = self._db.conn.execute("SELECT * FROM commands ORDER BY name").fetchall()
        return [self._from_row(r) for r in rows]

    def get(self, name: str) -> Command | None:
        row = self._db.conn.execute("SELECT * FROM commands WHERE name = ?", (name,)).fetchone()
        return self._from_row(row) if row else None

    def get_by_alias(self, alias: str) -> Command | None:
        row = self._db.conn.execute(
            "SELECT * FROM commands WHERE instr(',' || aliases || ',', ',' || ? || ',') > 0", (alias.lower(),)
        ).fetchone()
        return self._from_row(row) if row else None

    def _owner_of(self, word: str, own_id: int | None, as_name: bool = True) -> str | None:
        """Nombre del OTRO comando personalizado que ya usa ``word`` como alias (o como nombre si ``as_name``)."""
        row = self._db.conn.execute(
            "SELECT name FROM commands WHERE id IS NOT ? AND ((? AND name = ?) OR"
            " instr(',' || aliases || ',', ',' || ? || ',') > 0)", (own_id, int(as_name), word, word)
        ).fetchone()
        return row["name"] if row else None

    def _check_aliases(self, name: str, aliases: tuple[str, ...], own_id: int | None) -> str:
        """Valida los alias y los devuelve como texto para la BD. Lanza ValueError."""
        clean: list[str] = []
        for raw in aliases:
            alias = normalize_alias(raw)
            if alias == name:
                raise ValueError(_("!{0} is already the name of the command.").format(alias))
            if alias in RESERVED_NAMES:
                raise ValueError(_("!{0} is a built-in command and cannot be used.").format(alias))
            owner = self._owner_of(alias, own_id)
            if owner:
                raise ValueError(_("!{0} is already used by the command !{1}.").format(alias, owner))
            if alias not in clean:
                clean.append(alias)
        if len(clean) > MAX_ALIASES:
            raise ValueError(_("At most {0} other names per command.").format(MAX_ALIASES))
        owner = self._owner_of(name, own_id, as_name=False)
        if owner:  # el nombre nuevo coincide con un alias de otro comando
            raise ValueError(_("!{0} is already another name of the command !{1}.").format(name, owner))
        return ",".join(clean)

    def add(self, cmd: Command) -> Command:
        name = normalize_name(cmd.name)
        self._validate(cmd)
        aliases = self._check_aliases(name, cmd.aliases, None)
        now = utc_now_iso()
        try:
            with self._db.conn:
                cur = self._db.conn.execute(
                    "INSERT INTO commands (name, response, permission, cooldown_s, platforms, enabled,"
                    " use_count, created_at, updated_at, aliases) VALUES (?,?,?,?,?,?,0,?,?,?)",
                    (name, cmd.response.strip(), int(cmd.permission), cmd.cooldown_s,
                     platforms_to_str(cmd.platforms), int(cmd.enabled), now, now, aliases),
                )
        except sqlite3.IntegrityError:
            raise ValueError(_("There is already a command !{0}.").format(name)) from None
        self._bus.commands_changed.emit()
        return replace(cmd, id=cur.lastrowid, name=name, use_count=0,
                       aliases=tuple(a for a in aliases.split(",") if a))

    def update(self, cmd: Command) -> None:
        if cmd.id is None:
            raise ValueError("Comando sin id")
        name = normalize_name(cmd.name)
        self._validate(cmd)
        aliases = self._check_aliases(name, cmd.aliases, cmd.id)
        try:
            with self._db.conn:
                self._db.conn.execute(
                    "UPDATE commands SET name=?, response=?, permission=?, cooldown_s=?, platforms=?,"
                    " enabled=?, updated_at=?, aliases=? WHERE id=?",
                    (name, cmd.response.strip(), int(cmd.permission), cmd.cooldown_s,
                     platforms_to_str(cmd.platforms), int(cmd.enabled), utc_now_iso(), aliases, cmd.id),
                )
        except sqlite3.IntegrityError:
            raise ValueError(_("There is already a command !{0}.").format(name)) from None
        self._bus.commands_changed.emit()

    def delete(self, cmd_id: int) -> None:
        with self._db.conn:
            self._db.conn.execute("DELETE FROM commands WHERE id = ?", (cmd_id,))
        self._bus.commands_changed.emit()

    def increment_use(self, cmd_id: int) -> int:
        with self._db.conn:
            self._db.conn.execute("UPDATE commands SET use_count = use_count + 1 WHERE id = ?", (cmd_id,))
        count = self._db.conn.execute("SELECT use_count FROM commands WHERE id = ?", (cmd_id,)).fetchone()[0]
        self._bus.commands_changed.emit()
        return count

    @staticmethod
    def _validate(cmd: Command) -> None:
        if not cmd.response.strip():
            raise ValueError(_("The answer cannot be empty."))
        if not 0 <= cmd.cooldown_s <= 86_400:
            raise ValueError(_("The waiting time must be between 0 and 86400 seconds."))
        if not cmd.platforms:
            raise ValueError(_("Choose at least one platform."))


# ----------------------------------------------------------------- servicio
class CommandService:
    """Escucha el chat, ejecuta comandos y responde."""

    def __init__(
        self,
        bot: "AlpekaBot",
        repo: CommandRepository,
        clock: Callable[[], float] = time.monotonic,
        fetch: Fetcher | None = None,
        disabled: list[str] | None = None,
        save_config: Callable[[], None] = lambda: None,
        aliases: dict[str, list[str]] | None = None,
    ) -> None:
        self._bot = bot
        self._repo = repo
        self._clock = clock
        self._fetch = fetch
        # Lista compartida con config.commands.disabled_builtins: se modifica en el sitio
        self._disabled = disabled if disabled is not None else []
        self._save_config = save_config
        # Diccionario compartido con config.commands.aliases (comando -> alias), también en el sitio
        self._aliases: dict[str, list[str]] = aliases if aliases is not None else {}
        self._alias_map: dict[str, str] = {}  # alias -> comando
        self._last_used: dict[str, float] = {}
        self._handlers: dict[str, tuple[Permission, BuiltinHandler]] = {}
        self._rebuild_aliases(drop_conflicts=True)
        self.register("addcmd", self._cmd_add, Permission.MODERATOR)
        self.register("editcmd", self._cmd_edit, Permission.MODERATOR)
        self.register("delcmd", self._cmd_del, Permission.MODERATOR)
        bot.bus.chat_message.connect(self._on_message)

    def register(self, name: str, handler: BuiltinHandler, permission: Permission = Permission.EVERYONE) -> None:
        """Registra un comando interno. Tiene prioridad sobre los personalizados."""
        name = name.lower()
        RESERVED_NAMES.add(name)
        self._handlers[name] = (permission, handler)

    def unregister(self, name: str) -> None:
        """Quita un comando interno (p. ej. al renombrar el del TTS): el nombre queda libre."""
        name = name.lower()
        RESERVED_NAMES.discard(name)
        self._handlers.pop(name, None)

    def is_taken(self, name: str) -> bool:
        """¿Ya hay un comando interno o personalizado (o un alias) con ese nombre?"""
        name = name.lower()
        return (name in self._handlers or name in self._alias_map or self._repo.get(name) is not None
                or self._repo.get_by_alias(name) is not None)

    # ------------------------------------------------------------------ alias
    def _rebuild_aliases(self, drop_conflicts: bool = False) -> None:
        """Recalcula alias -> comando y reserva los nombres. Al arrancar, quita los que chocan con
        un comando personalizado ya existente (el personalizado manda)."""
        for alias in self._alias_map:
            RESERVED_NAMES.discard(alias)
        self._alias_map = {}
        for canon, names in list(self._aliases.items()):
            keep: list[str] = []
            for alias in names:
                if (not is_valid_name(alias) or alias in self._alias_map or alias == canon
                        or (drop_conflicts and (self._repo.get(alias) or self._repo.get_by_alias(alias)))):
                    if drop_conflicts:
                        log.warning("Alias !%s de !%s descartado: ya lo usa otro comando", alias, canon)
                    continue
                self._alias_map[alias] = canon
                keep.append(alias)
            if drop_conflicts:
                self._aliases[canon] = keep
        RESERVED_NAMES.update(self._alias_map)

    def aliases(self, name: str) -> list[str]:
        """Alias de un comando del sistema."""
        return list(self._aliases.get(name.lower(), []))

    def set_aliases(self, name: str, aliases: list[str], save: bool = True) -> list[str]:
        """Cambia los alias de un comando del sistema. Lanza ValueError con un mensaje para el usuario."""
        name = name.lower()
        if name not in self._handlers:
            raise ValueError(_("!{0} is not a built-in command.").format(name))
        clean: list[str] = []
        for raw in aliases:
            alias = normalize_alias(raw)
            if alias == name:
                raise ValueError(_("!{0} is already the name of the command.").format(alias))
            if alias in self._handlers:
                raise ValueError(_("!{0} is already another built-in command.").format(alias))
            if self._alias_map.get(alias, name) != name:
                raise ValueError(_("!{0} is already another name of !{1}.").format(alias, self._alias_map[alias]))
            if self._repo.get(alias) or self._repo.get_by_alias(alias):
                raise ValueError(_("!{0} is already used by a custom command.").format(alias))
            if alias not in clean:
                clean.append(alias)
        if len(clean) > MAX_ALIASES:
            raise ValueError(_("At most {0} other names per command.").format(MAX_ALIASES))
        if clean:
            self._aliases[name] = clean
        else:
            self._aliases.pop(name, None)
        self._rebuild_aliases()
        if save:
            self._save_config()
            self._bot.bus.commands_changed.emit()
        return clean

    def move_aliases(self, old: str, new: str) -> None:
        """Al renombrar un comando (el del TTS), sus alias le siguen."""
        old, new = old.lower(), new.lower()
        if old in self._aliases:
            self._aliases[new] = self._aliases.pop(old)
            self._rebuild_aliases()

    def is_builtin(self, name: str) -> bool:
        return name.lower() in self._handlers

    def builtins(self) -> list[tuple[str, Permission]]:
        """Comandos internos registrados (nombre, permiso mínimo), para mostrarlos en la app."""
        return [(name, perm) for name, (perm, _h) in self._handlers.items()]

    def is_enabled(self, name: str) -> bool:
        """¿Está activo el comando interno? (desactivado = se ignora en el chat, el nombre sigue reservado)"""
        return name.lower() not in self._disabled

    def set_enabled(self, name: str, enabled: bool, save: bool = True) -> None:
        name = name.lower()
        if enabled == self.is_enabled(name):
            return
        if enabled:
            self._disabled.remove(name)
        else:
            self._disabled.append(name)
        if save:
            self._save_config()
            self._bot.bus.commands_changed.emit()

    def _on_message(self, msg: ChatMessage) -> None:
        moderation = getattr(self._bot, "moderation", None)
        if moderation is not None and moderation.is_blocked(msg):
            return  # el mensaje rompió un filtro: no se ejecuta
        if msg.text.startswith(PREFIX):
            spawn(self._safe_handle(msg))

    async def _safe_handle(self, msg: ChatMessage) -> None:
        try:
            await self.handle(msg)
        except Exception:
            log.exception("Error ejecutando comando %r", msg.text[:50])

    async def handle(self, msg: ChatMessage) -> str | None:
        """Procesa un mensaje. Devuelve la respuesta enviada (o None)."""
        client = self._bot.platforms.get(msg.platform)
        if client is None or msg.user_id == client.bot_user_id:
            return None  # nunca responder a los mensajes del propio bot
        parts = msg.text[len(PREFIX):].split()
        if not parts:
            return None
        name = parts[0].lower()

        builtin = self._handlers.get(name)
        if builtin is None:  # ¿es un alias de un comando del sistema?
            canon = self._alias_map.get(name)
            if canon in self._handlers:
                name, builtin = canon, self._handlers[canon]
        if builtin is not None:
            if not self.is_enabled(name):
                return None  # desactivado por el streamer: silencio, y no cae en un personalizado
            permission, handler = builtin
            reply = await handler(msg, parts[1:]) if msg.permission >= permission else None
        else:
            reply = await self._custom(name, parts[1:], msg)
        if reply:
            reply = reply[:MAX_REPLY_LEN]
            try:
                await self._bot.send_message(msg.platform, reply)
            except PlatformError as exc:
                log.warning("No se pudo responder a !%s: %s", name, exc)
        return reply

    async def _custom(self, name: str, args: list[str], msg: ChatMessage) -> str | None:
        cmd = self._repo.get(name) or self._repo.get_by_alias(name)
        if cmd is None or not cmd.enabled or msg.platform not in cmd.platforms:
            return None
        if msg.permission < cmd.permission:
            return None
        now = self._clock()
        last = self._last_used.get(cmd.name)
        if last is not None and now - last < cmd.cooldown_s:
            return None
        self._last_used[cmd.name] = now
        count = self._repo.increment_use(cmd.id)
        client = self._bot.platforms[msg.platform]
        ctx = RenderContext(
            platform=msg.platform,
            channel=client.channel_name,
            user_name=msg.user_name,
            args=args,
            count=count,
            stream=client.stream_info,
        )
        return await render(cmd.response, ctx, self._fetch)

    # ---------------------------------------------- !addcmd !editcmd !delcmd
    async def _cmd_add(self, msg: ChatMessage, _args: list[str]) -> str | None:
        return self._manage("addcmd", msg)

    async def _cmd_edit(self, msg: ChatMessage, _args: list[str]) -> str | None:
        return self._manage("editcmd", msg)

    async def _cmd_del(self, msg: ChatMessage, _args: list[str]) -> str | None:
        return self._manage("delcmd", msg)

    def _manage(self, name: str, msg: ChatMessage) -> str | None:
        at = f"@{msg.user_name}"
        parts = msg.text.split(maxsplit=2)  # ["!addcmd", "!nombre", "respuesta..."]
        try:
            if name == "delcmd":
                if len(parts) < 2:
                    return _("{0} Use: !delcmd !name").format(at)
                cmd_name = normalize_name(parts[1])
                cmd = self._repo.get(cmd_name)
                if cmd is None:
                    return _("{0} There is no command !{1}.").format(at, cmd_name)
                self._repo.delete(cmd.id)
                return _("{0} Command !{1} deleted.").format(at, cmd_name)

            if len(parts) < 3:
                return _("{0} Use: !{1} !name answer").format(at, name)
            cmd_name, response = normalize_name(parts[1]), parts[2]
            if name == "addcmd":
                self._repo.add(Command(name=cmd_name, response=response))
                return _("{0} Command !{1} created.").format(at, cmd_name)
            cmd = self._repo.get(cmd_name)
            if cmd is None:
                return _("{0} There is no command !{1}.").format(at, cmd_name)
            self._repo.update(replace(cmd, response=response))
            return _("{0} Command !{1} updated.").format(at, cmd_name)
        except ValueError as exc:
            return f"{at} {exc}"
