"""Configuración NO secreta del bot, guardada en ``data/config.json``.

Los secretos (client secret, tokens) nunca van aquí: ver ``credentials.py``.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field, fields

from .i18n import _
from .paths import CONFIG_FILE, ensure_dirs

log = logging.getLogger(__name__)


@dataclass
class TwitchConfig:
    # La app de Twitch es compartida (platforms/twitch/auth.py:CLIENT_ID): aquí no hay credenciales.
    # Las claves antiguas client_id / redirect_url de config.json se ignoran al cargar.
    auto_connect: bool = False


@dataclass
class KickConfig:
    # False = app compartida de AlpekaBOT vía el intermediario de Cloudflare (relay/).
    # True = app propia + ngrok (avanzado): usa los campos de abajo.
    use_own_app: bool = False
    client_id: str = ""
    # Debe coincidir EXACTAMENTE con la "Redirect URL" de la app en kick.com → Settings → Developer
    redirect_url: str = "http://localhost:17564/callback"
    # Dominio estático gratuito de ngrok, p. ej. "mi-bot.ngrok-free.app"
    ngrok_domain: str = ""


@dataclass
class SongRequestConfig:
    enabled: bool = True          # peticiones abiertas
    permission: int = 0           # Permission mínimo para !sr (0 = Todos)
    max_duration_min: int = 10
    max_per_user: int = 3         # canciones pendientes por usuario
    volume: int = 50
    shuffle: bool = False         # el respaldo suena en orden aleatorio (sin repetir hasta acabar la vuelta)


DEFAULT_LINK_WHITELIST = ("twitch.tv", "clips.twitch.tv", "kick.com", "youtube.com", "youtu.be")


@dataclass
class ModerationConfig:
    enabled: bool = True              # interruptor general de los filtros automáticos
    announce: bool = True             # avisar en el chat de cada sanción automática
    # Escalado por número de infracción: 0 = borrar + aviso, N > 0 = timeout de N s, -1 = ban
    escalation: list[int] = field(default_factory=lambda: [0, 60, 600])
    strike_reset_min: int = 60        # las infracciones se olvidan tras este tiempo sin otra
    links_enabled: bool = True
    links_exempt: int = 2             # Permission mínimo exento (2 = VIP)
    links_whitelist: list[str] = field(default_factory=lambda: list(DEFAULT_LINK_WHITELIST))
    permit_s: int = 60                # !permit: segundos para enviar UN enlace
    words_enabled: bool = True
    words_exempt: int = 3             # 3 = solo moderadores y streamer


@dataclass
class VTubeStudioConfig:
    enabled: bool = False         # conectar a VTube Studio (se reconecta solo)
    host: str = "127.0.0.1"
    port: int = 8001


@dataclass
class TtsConfig:
    enabled: bool = False         # apagado hasta que el streamer lo active: cualquiera podría hablar
    command: str = "tts"          # nombre del comando, sin el prefijo
    # modos activos: "command" (!tts) y "reward" (canje) se combinan; "chat" (todo el chat) va solo.
    # Solo se cambian con TtsService.set_mode
    modes: list = field(default_factory=lambda: ["command"])
    permission: int = 0           # Permission mínimo del comando (0 = Todos)
    cooldown_s: int = 10          # cooldown POR USUARIO (comando y todo el chat)
    # premios del modo canje, uno por plataforma: [{"platform": "twitch", "id": "...", "title": "..."}]
    rewards: list = field(default_factory=list)
    max_chars: int = 200
    max_queue: int = 10
    read_name: bool = False       # «Pepe dice: hola»
    skip_emotes: bool = True      # no leer los emotes de Twitch y Kick
    voice: str = "es-MX-DaliaNeural"
    rate: int = 0                 # velocidad en %, de -50 a 50
    volume: int = 100
    output_device: str = ""       # id del dispositivo de audio ("" = predeterminado de Windows)
    # Pausar el TTS mientras el streamer habla (micrófono). Apagado por defecto: no se abre el micrófono sin pedirlo
    pause_on_voice: bool = False
    mic_device: str = ""          # id del micrófono ("" = ninguno elegido)
    mic_threshold: int = 15       # volumen (1-100) desde el que cuenta como voz
    mic_silence_ms: int = 1500    # silencio necesario para seguir leyendo
    # Lista negra de usuarios que el TTS nunca lee (ni comando, ni canje, ni todo el chat): "plataforma:nombre".
    # Se cambia con TtsService.block_user / unblock_user. «blocked_seeded» recuerda qué cuentas propias
    # (streamer y bot de cada plataforma, «plataforma:rol») ya entraron solas, para no volver a ponerlas si se quitan.
    blocked_users: list = field(default_factory=list)
    blocked_seeded: list = field(default_factory=list)


@dataclass
class AssistantConfig:
    """Asistente de voz: «<palabra de activación>, <orden>». Apagado por defecto: no se abre el micrófono sin pedirlo."""

    enabled: bool = False
    wake_word: str = "alpeka"
    hotkey: str = ""              # atajo global opcional ("ctrl+alt+space"): habla sin palabra de activación
    mic_device: str = ""          # id del micrófono ("" = ninguno elegido)
    # frases que disparan cada orden {"category": [...], "clip": [...], "music": [...]}; falta = las de por defecto
    phrases: dict = field(default_factory=dict)
    disabled: list = field(default_factory=list)  # órdenes apagadas (claves)
    model: str = "base"           # tamaño de Whisper: tiny / base / small (más grande = entiende mejor, tarda más)
    mic_threshold: int = 10       # volumen (1-100) desde el que cuenta como voz
    sounds: bool = True           # pitido al lograr la orden y otro al no entenderla (salida del TTS)


@dataclass
class OverlayConfig:
    """Overlay «Sonando ahora» para OBS (fuente de navegador servida por la app en 127.0.0.1)."""

    enabled: bool = True
    port: int = 17565             # fijo: así la URL puesta en OBS no cambia
    # Contenido
    header_text: str = _("Now playing")
    show_header: bool = True
    show_cover: bool = True
    show_channel: bool = True
    show_requester: bool = True
    show_platform: bool = True
    show_progress: bool = True
    show_time: bool = True
    # Estilo
    width: int = 460              # px
    font: str = "Inter"
    font_scale: int = 100         # %
    accent: str = "#9146ff"
    background: str = "#11131a"
    bg_opacity: int = 85          # %
    text_color: str = "#ffffff"
    subtext_color: str = "#a3a9bb"
    radius: int = 14
    border: bool = True
    shadow: bool = True
    cover_size: int = 84
    cover_radius: int = 10
    blur_cover: bool = True       # fondo difuminado con la portada
    # Comportamiento
    hide_when_idle: bool = True
    hide_when_paused: bool = False
    show_backup: bool = True
    animation: str = "slide"      # slide | fade | none
    custom_css: str = ""


# Alias en español que traen de serie los comandos del sistema (comando -> alias). Se pueden editar.
DEFAULT_ALIASES: dict[str, list[str]] = {
    "sr": ["pedir"],
    "song": ["cancion"],
    "queue": ["cola"],
    "wrongsong": ["quitar"],
    "skip": ["saltar"],
    "pause": ["pausa"],
    "play": ["reproducir"],
    "volume": ["volumen"],
    "clearqueue": ["limpiarcola"],
    "timeout": ["silenciar"],
    "ban": ["banear"],
    "unban": ["desbanear"],
    "permit": ["permitir"],
    "skiptts": ["saltartts"],
    "title": ["titulo"],
    "game": ["juego"],
}


@dataclass
class CommandsConfig:
    # Comandos del sistema (!ban, !sr, !skiptts…) desactivados: el bot los ignora en el chat,
    # pero el nombre sigue reservado (no se puede crear uno personalizado con ese nombre).
    disabled_builtins: list[str] = field(default_factory=list)
    # Permiso mínimo de !clip (0 = cualquiera): los clips salen en el canal del streamer. Se cambia en «Directo»
    clip_permission: int = 0
    # Alias de los comandos del sistema: comando -> [alias]. Si falta la clave en config.json, se usan los de serie.
    aliases: dict[str, list[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in DEFAULT_ALIASES.items()})


DISCORD_ALERTS = ("live", "clip", "schedule")


@dataclass
class DiscordConfig:
    # "everyone": menciona @everyone, "image": imagen del directo (solo el aviso de directo las usa). Un aviso por clave de DISCORD_ALERTS ("live" sirve a Twitch y Kick), cada uno con su canal de Discord: {"enabled", "title", "text"}.
    # Título y texto vacíos = los de serie (en el idioma de la app; ver features/discord.py). El autor y el pie
    # de los embeds los fija la app. La URL del webhook de cada aviso es un secreto: va en el keyring.
    alerts: dict[str, dict] = field(default_factory=lambda: {
        k: {"enabled": True, "title": "", "text": "", "everyone": False, "image": True} for k in DISCORD_ALERTS})


@dataclass
class UpdatesConfig:
    # Canal beta: además de la versión estable, ofrece las pre-releases. Nunca baja de versión.
    beta: bool = False


@dataclass
class UiConfig:
    # Cuenta del streamer cuyo nombre y foto salen en la barra lateral: "twitch", "kick" o "" (automático)
    profile_platform: str = ""
    # Idioma de la app: "" = el de Windows, o un código de i18n.LANGUAGES. Se aplica al abrir la app
    language: str = ""
    # Fotos de perfil de los usuarios en el chat (se descargan de Twitch y Kick)
    chat_avatars: bool = True
    # Al cerrar la ventana la app sigue en la bandeja del sistema (se sale desde su menú)
    close_to_tray: bool = False


@dataclass
class AppConfig:
    twitch: TwitchConfig = field(default_factory=TwitchConfig)
    kick: KickConfig = field(default_factory=KickConfig)
    songs: SongRequestConfig = field(default_factory=SongRequestConfig)
    moderation: ModerationConfig = field(default_factory=ModerationConfig)
    vtube: VTubeStudioConfig = field(default_factory=VTubeStudioConfig)
    tts: TtsConfig = field(default_factory=TtsConfig)
    assistant: AssistantConfig = field(default_factory=AssistantConfig)
    overlay: OverlayConfig = field(default_factory=OverlayConfig)
    commands: CommandsConfig = field(default_factory=CommandsConfig)
    discord: DiscordConfig = field(default_factory=DiscordConfig)
    updates: UpdatesConfig = field(default_factory=UpdatesConfig)
    ui: UiConfig = field(default_factory=UiConfig)

    @classmethod
    def load(cls) -> "AppConfig":
        ensure_dirs()
        if not CONFIG_FILE.exists():
            return cls()
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.exception("No se pudo leer %s; se usa la configuración por defecto", CONFIG_FILE)
            return cls()
        return cls(
            twitch=_from_dict(TwitchConfig, raw.get("twitch", {})),
            kick=_from_dict(KickConfig, raw.get("kick", {})),
            songs=_from_dict(SongRequestConfig, raw.get("songs", {})),
            moderation=_from_dict(ModerationConfig, raw.get("moderation", {})),
            vtube=_from_dict(VTubeStudioConfig, raw.get("vtube", {})),
            tts=_from_dict(TtsConfig, _migrate_tts(raw.get("tts", {}))),
            assistant=_from_dict(AssistantConfig, raw.get("assistant", {})),
            overlay=_from_dict(OverlayConfig, raw.get("overlay", {})),
            commands=_from_dict(CommandsConfig, raw.get("commands", {})),
            discord=_from_dict(DiscordConfig, raw.get("discord", {})),
            updates=_from_dict(UpdatesConfig, raw.get("updates", {})),
            ui=_from_dict(UiConfig, raw.get("ui", {})),
        )

    def save(self) -> None:
        ensure_dirs()
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, CONFIG_FILE)  # escritura atómica


def _migrate_tts(data: dict) -> dict:
    """Hasta la 1.3.1 había un solo modo (``mode``); ahora es una lista (``modes``)."""
    if isinstance(data, dict) and "modes" not in data and isinstance(data.get("mode"), str):
        return {**data, "modes": [data["mode"]]}
    return data


def _from_dict(cls, data: dict):
    """Crea el dataclass ignorando claves desconocidas (compatibilidad entre versiones)."""
    known = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in known})
