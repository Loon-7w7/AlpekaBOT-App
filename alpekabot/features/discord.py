"""Avisos a Discord con webhooks: directo iniciado (Twitch y Kick, mismo aviso) y clips de !clip.

Cada aviso es independiente: su propio webhook (un canal de Discord), su interruptor y sus textos.
Los embeds llevan autor y pie fijos de la app. La URL de cada webhook es un secreto (con ella cualquiera
escribe en el canal): va en el keyring y nunca se loguea.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import aiohttp
from PySide6.QtCore import QDate, QLocale

from .. import credentials, i18n
from ..config import DISCORD_ALERTS, DiscordConfig
from ..core.models import Platform, ScheduleSegment, StreamInfo
from ..core.util import spawn
from ..i18n import _
from ..platforms.base import PlatformClient

log = logging.getLogger(__name__)

SECRET_PREFIX = "discord/webhook/"
WEBHOOK_RE = re.compile(r"^https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+$")
LIVE_MAX_AGE_S = 600  # un directo que empezó hace más: la app se abrió con él en marcha, no se avisa
TIMEOUT_S = 10
COLORS = {Platform.TWITCH: 0x9146FF, Platform.KICK: 0x53FC18}
# Imágenes fijas, alojadas en el repo público (rama main, carpeta docs/discord)
IMAGES = "https://raw.githubusercontent.com/Loon-7w7/AlpekaBOT-App/main/docs/discord"
# Kick no da una imagen pública del directo: su aviso lleva este banner fijo
KICK_BANNER = f"{IMAGES}/kick_banner.webp"
AUTHOR_NAME = "AlpekaBot"
AUTHOR_ICON = f"{IMAGES}/author.png"


@dataclass(frozen=True)
class AlertKind:
    key: str
    name: str          # nombre en la página
    description: str
    platforms: tuple[Platform, ...]  # redes de las que puede venir (cada una con su color de embed)
    title: str         # título de serie
    text: str          # texto de serie
    live_options: bool = False  # admite @everyone e imagen del directo (solo el aviso de directo)


KINDS: dict[str, AlertKind] = {k.key: k for k in (
    AlertKind("live", _("Stream started"), _("Sent when your stream starts on Twitch or Kick."),
              (Platform.TWITCH, Platform.KICK), "$title", _("$channel is live on $platform! Come and say hi."), True),
    AlertKind("clip", _("New clip"), _("Sent with the link of each clip made with !clip."),
              (Platform.TWITCH,), _("New clip!"), _("A new clip of $channel on $platform. Watch it and share it!")),
    AlertKind("schedule", _("Weekly schedule"),
              _("Sent by the button in the stream calendar: one week of streams, Monday to Sunday."),
              (Platform.TWITCH,), _("Streams of the week $week"), _("This is what is planned on $channel. See you there!")),
)}
assert tuple(KINDS) == DISCORD_ALERTS


class DiscordError(Exception):
    """Mensaje apto para el usuario (no incluye la URL del webhook)."""


def fill(template: str, values: dict[str, str]) -> str:
    """Cambia $nombre por su valor en una sola pasada (lo ya sustituido no se vuelve a interpretar)."""
    return re.sub(r"\$(\w+)", lambda m: values.get(m.group(1), m.group(0)), template)


def message_text(kind: AlertKind, settings: dict, values: dict[str, str]) -> str:
    """Texto del embed. El enlace sale SIEMPRE: si el usuario no puso $url, se añade al final."""
    text = fill(settings.get("text") or kind.text, values)
    url = values.get("url", "")
    return (text if not url or url in text else f"{text}\n{url}")[:2000]


def build_embed(kind: AlertKind, platform: Platform, settings: dict, values: dict[str, str], url: str,
                now: datetime, game: str = "", image: str = "") -> dict:
    """Embed de un aviso. Autor y pie son fijos; título y texto salen de los ajustes del aviso."""
    embed = {
        "color": COLORS[platform],  # cada red su color
        "author": {"name": AUTHOR_NAME, "icon_url": AUTHOR_ICON},
        "title": fill(settings.get("title") or kind.title, values)[:256],
        "description": message_text(kind, settings, values),
        "footer": {"text": now.astimezone().strftime("%d/%m/%Y %H:%M")},
    }
    if url:
        embed["url"] = url
    if image:
        embed["image"] = {"url": image}
    if game:
        embed["fields"] = [{"name": _("Category"), "value": game, "inline": True}]
    return embed


class DiscordNotifier:
    def __init__(self, bus, config: DiscordConfig, platforms: Mapping[Platform, PlatformClient],
                 get_url: Callable[[str], str | None] = lambda key: credentials.get_secret(SECRET_PREFIX + key),
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 save_config: Callable[[], None] = lambda: None) -> None:
        self.config = config
        self._save_config = save_config
        self._platforms = platforms
        self._get_url = get_url
        self._now = now
        self._announced: dict[Platform, datetime] = {}  # directo ya avisado (por su hora de inicio)
        bus.stream_status.connect(self._on_stream)
        bus.clip_created.connect(self._on_clip)

    # ------------------------------------------------------------- ajustes
    def settings(self, key: str) -> dict:
        return {"enabled": True, "title": "", "text": "", "everyone": False, "image": True, **self.config.alerts.get(key, {})}

    def update(self, key: str, **changes) -> None:
        self.config.alerts[key] = {**self.settings(key), **changes}
        self._save_config()

    def url(self, key: str) -> str:
        return self._get_url(key) or ""

    def set_url(self, key: str, text: str) -> None:
        """Guarda la URL del webhook de un aviso ('' la borra). ``ValueError`` si no es de Discord."""
        text = text.strip()
        if text and not WEBHOOK_RE.match(text):
            raise ValueError(_("That is not a Discord webhook link."))
        if text:
            credentials.set_secret(SECRET_PREFIX + key, text)
        else:
            credentials.delete_secret(SECRET_PREFIX + key)

    # ------------------------------------------------------------- envío
    async def _post(self, key: str, embed: dict, everyone: bool = False) -> None:
        url = self.url(key)
        if not url:
            raise DiscordError(_("Paste the webhook link first."))
        try:
            timeout = aiohttp.ClientTimeout(total=TIMEOUT_S)
            async with aiohttp.ClientSession(timeout=timeout) as http, \
                    http.post(url, json={"username": AUTHOR_NAME, "embeds": [embed],
                                    # sin «parse» Discord no avisaría a nadie aunque el texto lleve @everyone
                                    "content": "@everyone" if everyone else "",
                                    "allowed_mentions": {"parse": ["everyone"] if everyone else []}}) as r:
                if r.status >= 300:
                    raise DiscordError(_("Discord did not accept the message (code {0}). Check the link.").format(r.status))
        except (aiohttp.ClientError, TimeoutError):
            raise DiscordError(_("Could not reach Discord.")) from None  # sin el texto del error: lleva la URL

    async def send_test(self, key: str) -> str | None:
        """Manda el aviso de prueba (uno por red) con el canal y el enlace reales de cada red.

        Si la red no está conectada todavía no se conoce su canal: ese embed lleva datos de ejemplo.
        """
        kind = KINDS[key]
        try:
            for p in kind.platforms:
                values, client = sample_values(p), self._platforms.get(p)
                if client is not None and client.channel_url:
                    values.update(channel=client.channel_name, url=client.channel_url)
                image = self._image(p, client) if self.settings(key)["image"] else ""
                embed = build_embed(kind, p, self.settings(key), values, values["url"], self._now(),
                                    "" if key == "schedule" else _("Just Chatting"), image)
                if key == "schedule":  # la prueba muestra la semana en blanco con el formato real
                    today = date.today()
                    embed["fields"] = week_fields(today - timedelta(days=today.weekday()), [])
                await self._post(key, embed)
        except DiscordError as exc:
            return str(exc)
        return None

    async def send_schedule(self, monday: date, segments: list[ScheduleSegment]) -> str | None:
        """Publica la semana que empieza en ``monday`` (lunes a domingo). Devuelve un error, o None si salió bien."""
        key = "schedule"
        if not self.settings(key)["enabled"]:
            return _("The weekly schedule announcement is off. Turn it on in the Discord page.")
        client = self._platforms.get(Platform.TWITCH)
        values = {"channel": client.channel_name if client else "", "platform": Platform.TWITCH.label, "title": "",
                  "game": "", "week": week_range(monday), "url": client.channel_url if client else ""}
        embed = build_embed(KINDS[key], Platform.TWITCH, self.settings(key), values, values["url"], self._now())
        embed["fields"] = week_fields(monday, segments)
        try:
            await self._post(key, embed)
        except DiscordError as exc:
            return str(exc)
        return None

    async def _announce(self, key: str, embed: dict, everyone: bool = False) -> None:
        try:
            await self._post(key, embed, everyone)
        except DiscordError as exc:
            log.warning("Discord: %s", exc)

    def _ready(self, key: str) -> bool:
        return bool(self.settings(key)["enabled"] and self.url(key))

    # ------------------------------------------------------------- eventos
    def _on_stream(self, info: StreamInfo) -> None:
        key = "live"
        started = info.started_at
        if not (info.is_live and started and self._ready(key)):
            return
        if self._announced.get(info.platform) == started:
            return  # cambió el título o la categoría del mismo directo
        self._announced[info.platform] = started
        if (self._now() - started).total_seconds() > LIVE_MAX_AGE_S:
            return
        client = self._platforms[info.platform]
        values = {"channel": client.channel_name, "platform": info.platform.label, "title": info.title,
                  "game": info.game, "url": client.channel_url}
        settings = self.settings("live")
        image = self._image(info.platform, client) if settings["image"] else ""
        spawn(self._announce("live", build_embed(KINDS["live"], info.platform, settings, values, client.channel_url,
                                                 self._now(), info.game, image), settings["everyone"]))

    @staticmethod
    def _image(platform: Platform, client: PlatformClient | None) -> str:
        """Imagen del aviso de directo: el banner fijo de Kick, o la imagen en vivo de Twitch."""
        return KICK_BANNER if platform is Platform.KICK else (client.stream_image_url if client else "")

    def _on_clip(self, platform: Platform, url: str) -> None:
        if not self._ready("clip"):
            return
        values = {"channel": self._platforms[platform].channel_name, "platform": platform.label, "url": url,
                  "title": "", "game": ""}
        spawn(self._announce("clip", build_embed(KINDS["clip"], platform, self.settings("clip"), values, url,
                                                 self._now())))


def sample_values(platform: Platform) -> dict[str, str]:
    """Datos de ejemplo para la vista previa y el mensaje de prueba."""
    return {"channel": "LoonVT", "platform": platform.label, "title": _("Playing with my friends!"),
            "game": _("Just Chatting"), "url": "https://example.com", "week": week_range(date.today())}


def week_range(monday: date) -> str:
    return f"{monday:%d/%m} – {monday + timedelta(days=6):%d/%m}"


def week_fields(monday: date, segments: list[ScheduleSegment]) -> list[dict]:
    """Un campo por día, de lunes a domingo; los días sin stream dicen «Rest». Los cancelados no salen."""
    locale = QLocale(i18n.current())
    by_day: dict[date, list[ScheduleSegment]] = defaultdict(list)
    for seg in sorted(segments, key=lambda s: s.start):
        if not seg.canceled:
            by_day[seg.start.astimezone().date()].append(seg)
    fields = []
    for i in range(7):
        day = monday + timedelta(days=i)
        name = locale.toString(QDate(day.year, day.month, day.day), "dddd d MMMM")
        lines = [f"{s.start.astimezone():%H:%M} {s.title}".strip() + (f" ({s.category})" if s.category else "")
                 for s in by_day.get(day, [])]
        fields.append({"name": name[:1].upper() + name[1:], "value": ("\n".join(lines) or _("Rest"))[:1024],
                       "inline": False})
    return fields
