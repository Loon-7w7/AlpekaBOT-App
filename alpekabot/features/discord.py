"""Avisos a Discord con webhooks: directo iniciado (Twitch y Kick, mismo aviso) y clips de !clip.

Cada aviso es independiente: su propio webhook (un canal de Discord), su interruptor y sus textos.
Los embeds llevan autor y pie fijos de la app. La URL de cada webhook es un secreto (con ella cualquiera
escribe en el canal): va en el keyring y nunca se loguea.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone

import aiohttp

from .. import credentials
from ..config import DISCORD_ALERTS, DiscordConfig
from ..core.models import Platform, StreamInfo
from ..core.util import spawn
from ..i18n import _
from ..platforms.base import PlatformClient

log = logging.getLogger(__name__)

SECRET_PREFIX = "discord/webhook/"
WEBHOOK_RE = re.compile(r"^https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+$")
LIVE_MAX_AGE_S = 600  # un directo que empezó hace más: la app se abrió con él en marcha, no se avisa
TIMEOUT_S = 10
COLORS = {Platform.TWITCH: 0x9146FF, Platform.KICK: 0x53FC18}
# Kick no da una imagen pública del directo: su aviso lleva este banner fijo.
# ⚠ Enlace de adjuntos de Discord: lleva firma y caduca; si deja de verse, subir la imagen a otro sitio fijo
KICK_BANNER = ("https://media.discordapp.net/attachments/1578468292220424222/1578468409606406155/banner_de_kick_live.png"
               "?ex=6b144ec3&is=6b12fd43&hm=a71c751475e435c8e2dcbb25121ecdc5349c92a2f6903f92ed83b938668e26b1"
               "&format=webp&quality=lossless")
AUTHOR_NAME = "AlpekaBot"
# ⚠ Enlace de adjuntos de Discord: lleva firma y caduca; si deja de verse, subir la imagen a otro sitio fijo
AUTHOR_ICON = ("https://media.discordapp.net/attachments/1118991588971004005/1578454234154926273/AlpekaBOT.png"
               "?ex=6b14418f&is=6b12f00f&hm=945abea6b33ee1ee3aaaef0bc7bdf22aae2ef12357e73054eb807f09d1837f22"
               "&format=webp&quality=lossless&width=1024&height=1024")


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
                await self._post(key, build_embed(kind, p, self.settings(key), values, values["url"], self._now(),
                                                  _("Just Chatting"), image))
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
            "game": _("Just Chatting"), "url": "https://example.com"}
