"""Asistente de voz: convierte lo que dices («Alpeka, cambia la categoría a Minecraft») en una orden y la ejecuta.

Esta parte no sabe nada de audio: recibe texto. El micrófono y Whisper están en ``ui/voice_capture.py`` e
``integrations/speech.py``.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Callable

from ..config import AssistantConfig
from ..core.event_bus import EventBus
from ..core.models import Platform
from ..i18n import _
from ..platforms.base import PlatformError
from .stream_control import StreamControl, category_text
from .youtube import YouTubeError

if TYPE_CHECKING:
    from .songs import SongService
    from .tts import TtsService

log = logging.getLogger(__name__)

(CATEGORY, TITLE, CLIP, MUSIC, SKIP, PREVIOUS, PAUSE, RESUME, NOW_PLAYING, VOLUME_UP, VOLUME_DOWN, VOLUME_SET,
 CLEAR_QUEUE, FAVORITE, SILENCE_TTS) = (
    "category", "title", "clip", "music", "skip", "previous", "pause", "resume", "now_playing", "volume_up",
    "volume_down", "volume_set", "clear_queue", "favorite", "silence_tts")
VOLUME_STEP = 10


@dataclass(frozen=True)
class OrderKind:
    key: str
    name: str            # título en la lista (como los avisos de Discord)
    description: str
    example: str
    needs_name: bool     # lleva algo detrás (la categoría, la canción, el volumen…)
    phrases: tuple[str, ...]  # frases de fábrica, en español e inglés a la vez


KINDS: dict[str, OrderKind] = {k.key: k for k in (
    OrderKind(CATEGORY, _("Change the category"), _("Puts the category you say on all the connected platforms."),
              _("“Alpeka, change the category to Minecraft”"), True,
              ("cambia la categoría a", "cambia la categoria a", "pon la categoría", "cambia el juego a",
               "change the category to", "set the category to")),
    OrderKind(TITLE, _("Change the title"), _("Puts the title you say on all the connected platforms."),
              _("“Alpeka, change the title to Playing with friends”"), True,
              ("cambia el título a", "cambia el titulo a", "pon el título", "pon el titulo", "change the title to")),
    OrderKind(CLIP, _("Make a clip"), _("Makes a clip of the live stream."),
              _("“Alpeka, make a clip”"), False,
              ("saca un clip", "haz un clip", "crea un clip", "clip", "make a clip", "clip it")),
    OrderKind(MUSIC, _("Play a song"), _("Adds the song you say to the queue."),
              _("“Alpeka, play music Despacito”"), True,
              ("pon música", "pon musica", "pon la canción", "pon la cancion", "play music", "play the song")),
    OrderKind(SKIP, _("Next song"), _("Skips the song that is playing."),
              _("“Alpeka, next song”"), False,
              ("siguiente canción", "siguiente cancion", "salta la canción", "salta la cancion", "next song",
               "skip the song")),
    OrderKind(PREVIOUS, _("Previous song"), _("Goes back to the song before."),
              _("“Alpeka, previous song”"), False,
              ("canción anterior", "cancion anterior", "vuelve a la canción anterior", "previous song")),
    OrderKind(PAUSE, _("Pause the music"), _("Pauses the song that is playing."),
              _("“Alpeka, pause the music”"), False,
              ("pausa la música", "pausa la musica", "pausa la canción", "pausa la cancion", "pause the music",
               "pause the song")),
    OrderKind(RESUME, _("Resume the music"), _("Plays again after a pause."),
              _("“Alpeka, resume the music”"), False,
              ("sigue la música", "sigue la musica", "continúa la música", "continua la musica", "reanuda la música",
               "reanuda la musica", "resume the music")),
    OrderKind(NOW_PLAYING, _("What is playing"), _("Shows the song that is playing."),
              _("“Alpeka, what is playing”"), False,
              ("qué suena", "que suena", "qué canción es", "que cancion es", "what is playing", "what song is this")),
    OrderKind(VOLUME_UP, _("Volume up"), _("Raises the music volume."),
              _("“Alpeka, volume up”"), False,
              ("sube el volumen", "más volumen", "mas volumen", "volume up", "turn it up")),
    OrderKind(VOLUME_DOWN, _("Volume down"), _("Lowers the music volume."),
              _("“Alpeka, volume down”"), False,
              ("baja el volumen", "menos volumen", "volume down", "turn it down")),
    OrderKind(VOLUME_SET, _("Set the volume"), _("Puts the music volume at the number you say (0 to 100)."),
              _("“Alpeka, volume 50”"), True,
              ("pon el volumen a", "pon el volumen en", "volumen", "set the volume to", "volume")),
    OrderKind(CLEAR_QUEUE, _("Clear the queue"), _("Removes the songs that people asked for."),
              _("“Alpeka, clear the queue”"), False,
              ("vacía la cola", "vacia la cola", "borra la cola", "clear the queue")),
    OrderKind(FAVORITE, _("Favorite song"), _("Adds the song that is playing to your favorites."),
              _("“Alpeka, favorite this song”"), False,
              ("añade la canción a favoritos", "anade la cancion a favoritos", "guarda la canción", "guarda la cancion",
               "favorite this song")),
    OrderKind(SILENCE_TTS, _("Silence the voice"), _("Stops the text to voice message that is being read."),
              _("“Alpeka, silence the voice”"), False,
              ("calla el tts", "calla la voz", "silencia la voz", "silence the voice", "skip the tts")),
)}
DEFAULT_PHRASES = {k: list(v.phrases) for k, v in KINDS.items()}
NEEDS_NAME = tuple(k for k, v in KINDS.items() if v.needs_name)
WAKE_WINDOW = 3          # la palabra de activación debe estar entre las primeras palabras («oye alpeka…»)
SIMILAR = 0.65           # Whisper no escribe siempre igual («pon música» → «por música», «alpeka» → «alpaca»)
JOINED_SIMILAR = 0.8    # más estricto: aquí se comparan frases enteras sin espacios
MAX_NAME_CHARS = 100
_NUMBER_WORDS = {  # Whisper suele escribir cifras; esto cubre cuando escribe palabras
    "cero": 0, "diez": 10, "veinte": 20, "treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60,
    "setenta": 70, "ochenta": 80, "noventa": 90, "cien": 100, "ciento": 100,
    "zero": 0, "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90, "hundred": 100,
}


@dataclass(frozen=True)
class Order:
    kind: str | None   # None = dijo la palabra de activación pero no se entendió la orden
    name: str = ""     # lo que va detrás (la categoría, la canción), tal como se transcribió
    heard: str = ""


def _fold(word: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", word.casefold()) if unicodedata.category(c) != "Mn")


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text)


def _eat(folded: list[str], phrase: list[str]) -> int:
    """Cuántas palabras de ``folded`` forman ``phrase`` al principio (0 si no coincide)."""
    if not phrase:
        return 0
    if len(folded) >= len(phrase) and all(
            a == b or SequenceMatcher(None, a, b).ratio() >= SIMILAR for a, b in zip(folded, phrase)):
        return len(phrase)
    # Whisper parte o junta palabras («al peca» por «alpeka», «sakan clip» por «saca un clip»): se comparan las letras juntas
    target, best = "".join(phrase), (0.0, 0)
    for k in range(max(1, len(phrase) - 2), min(len(folded), len(phrase) + 2) + 1):
        joined = "".join(folded[:k])
        if abs(len(joined) - len(target)) > len(target) / 4:  # «volumen30» no es «sube el volumen»
            continue
        ratio = SequenceMatcher(None, joined, target).ratio()
        needed = 0.88 if k == 1 < len(phrase) else JOINED_SIMILAR  # fundir todo en una palabra exige más parecido
        if ratio >= needed and ratio > best[0]:
            best = (ratio, k)
    return best[1]


def phrases_for(config: AssistantConfig) -> dict[str, list[str]]:
    custom = config.phrases if isinstance(config.phrases, dict) else {}
    return {k: [str(p) for p in custom.get(k) or default if str(p).strip()] for k, default in DEFAULT_PHRASES.items()}


def is_enabled(config: AssistantConfig, kind: str) -> bool:
    return kind not in (config.disabled if isinstance(config.disabled, list) else [])


def parse(text: str, config: AssistantConfig, forced: bool = False) -> Order | None:
    """``None`` si no empieza con la palabra de activación (a menos que ``forced``: se pulsó el atajo)."""
    words = _words(text)
    folded = [_fold(w) for w in words]
    start = 0
    wake = [_fold(w) for w in _words(config.wake_word)]
    for i in range(min(WAKE_WINDOW, len(folded))):
        n = _eat(folded[i:], wake)
        if n:
            start = i + n
            break
    else:
        if not forced:
            return None
    rest, rest_words = folded[start:], words[start:]
    options = [(p, kind) for kind, plist in phrases_for(config).items() if is_enabled(config, kind) for p in plist]
    for phrase, kind in sorted(options, key=lambda o: -len(_words(o[0]))):  # la frase más larga primero
        n = _eat(rest, [_fold(w) for w in _words(phrase)])
        if n:
            return Order(kind, " ".join(rest_words[n:])[:MAX_NAME_CHARS], text)
    return Order(None, heard=text)


def parse_number(text: str) -> int | None:
    """«50», «cincuenta» o «al 50 por ciento» → 50 (0 a 100)."""
    found = re.search(r"\d+", text)
    if found:
        value = int(found.group())
    else:
        value = next((_NUMBER_WORDS[_fold(w)] for w in _words(text) if _fold(w) in _NUMBER_WORDS), None)
    return None if value is None else max(0, min(100, value))


class AssistantService:
    def __init__(self, bus: EventBus, config: AssistantConfig, stream: StreamControl, songs: "SongService",
                 requester: Callable[[], tuple[str, Platform]],
                 save_config: Callable[[], None] = lambda: None, tts: "TtsService | None" = None) -> None:
        self.bus, self.config = bus, config
        self._save_config = save_config
        self._stream, self._songs, self._tts = stream, songs, tts
        self._requester = requester  # (nombre del streamer, plataforma) para las canciones pedidas por voz

    def update(self, **changes) -> None:
        """Cambia y guarda ajustes (``enabled``, ``wake_word``, ``hotkey``, ``mic_device``, ``model``, ``mic_threshold``)."""
        for key, value in changes.items():
            if key not in ("enabled", "wake_word", "hotkey", "mic_device", "model", "mic_threshold", "sounds"):
                raise ValueError(_("Unknown setting: {0}").format(key))
            if key == "mic_threshold":
                value = max(1, min(100, int(value)))
            setattr(self.config, key, value)
        self._save_config()
        self.bus.assistant_changed.emit()

    def set_phrases(self, kind: str, phrases: list[str]) -> None:
        """Frases que disparan una orden; vacío = vuelve a las de fábrica."""
        if kind not in KINDS:
            raise ValueError(_("Unknown order."))
        clean = [p.strip() for p in phrases if p.strip()]
        if not isinstance(self.config.phrases, dict):
            self.config.phrases = {}
        if clean:
            self.config.phrases[kind] = clean
        else:
            self.config.phrases.pop(kind, None)
        self._save_config()
        self.bus.assistant_changed.emit()

    def set_order_enabled(self, kind: str, on: bool) -> None:
        if kind not in KINDS:
            raise ValueError(_("Unknown order."))
        if not isinstance(self.config.disabled, list):
            self.config.disabled = []
        if on and kind in self.config.disabled:
            self.config.disabled.remove(kind)
        elif not on and kind not in self.config.disabled:
            self.config.disabled.append(kind)
        self._save_config()
        self.bus.assistant_changed.emit()

    def _say(self, text: str, kind: str = "ok") -> str:
        log.log(logging.WARNING if kind == "error" else logging.INFO, "Asistente: %s", text)
        self.bus.assistant_event.emit(text, kind)
        return text

    async def handle(self, text: str, forced: bool = False) -> str | None:
        """Interpreta y ejecuta lo dicho. Devuelve lo que se mostró (None = no era para el asistente)."""
        order = parse(text, self.config, forced)
        if order is None:
            return None
        log.info("Asistente: entendí «%s»", text.strip())
        if order.kind is None:
            return self._say(_("I heard “{0}” but I did not understand the order.").format(text.strip()), "error")
        if order.kind in NEEDS_NAME and not order.name.strip():
            return self._say(_("I did not catch the name. Try again."), "error")
        try:
            return self._say(await self._run(order))
        except (PlatformError, YouTubeError) as exc:
            return self._say(str(exc), "error")
        except Exception:
            log.exception("Asistente: error ejecutando la orden")
            return self._say(_("Unexpected error (see the console)."), "error")

    async def _run(self, order: Order) -> str:
        kind, songs = order.kind, self._songs
        if kind == CATEGORY:
            return await self._category(order.name)
        if kind == TITLE:
            return await self._title(order.name)
        if kind == CLIP:
            return await self._clip()
        if kind == MUSIC:
            who, platform = self._requester()
            song = await songs.add_from_app(order.name, who, platform)
            return _("Added to the queue: {0}").format(song.title)
        if kind == SKIP:
            skipped = songs.skip()
            return _("Skipped: {0}").format(skipped.title) if skipped else _("No song is playing.")
        if kind == PREVIOUS:
            back = songs.previous()
            return _("Back to: {0}").format(back.title) if back else _("There is no previous song.")
        if kind == PAUSE:
            if songs.status.current is None:
                return _("No song is playing.")
            songs.pause()
            return _("Music paused.")
        if kind == RESUME:
            songs.play()
            return _("Music playing.")
        if kind == NOW_PLAYING:
            current = songs.status.current
            return _("Playing: {0}").format(current.title) if current else _("No song is playing.")
        if kind in (VOLUME_UP, VOLUME_DOWN):
            step = VOLUME_STEP if kind == VOLUME_UP else -VOLUME_STEP
            return _("Volume: {0}%").format(songs.set_volume(songs.config.volume + step))
        if kind == VOLUME_SET:
            value = parse_number(order.name)
            if value is None:
                return _("I did not catch the number. Try again.")
            return _("Volume: {0}%").format(songs.set_volume(value))
        if kind == CLEAR_QUEUE:
            return _("Queue cleared ({0} songs).").format(songs.repo.queue_clear_pending())
        if kind == FAVORITE:
            current = songs.status.current
            if current is None:
                return _("No song is playing.")
            if songs.is_favorite(current.video_id):
                return _("{0} is already a favorite.").format(current.title)
            songs.toggle_favorite(current)
            return _("Added to favorites: {0}").format(current.title)
        if self._tts is not None:  # SILENCE_TTS
            self._tts.skip()
        return _("Voice silenced.")

    def _platforms(self) -> list[Platform]:
        platforms = self._stream.connected()
        if not platforms:
            raise PlatformError(_("No platform is connected."))
        return platforms

    async def _category(self, name: str) -> str:
        results, applied = await self._stream.set_category(name, self._platforms())
        return self._stream._summary(results, category_text(applied))  # noqa: SLF001

    async def _title(self, title: str) -> str:
        results = await self._stream.set_title(title, self._platforms())
        return self._stream._summary(results, _("Title changed."))  # noqa: SLF001

    async def _clip(self) -> str:
        made, failed = [], []
        for p in self._platforms():
            try:
                url = await self._stream.make_clip(p)
            except PlatformError as exc:
                failed.append(f"{p.label}: {exc}")
                continue
            if url is None:  # cooldown: tras el primer clip las demás plataformas esperan
                if made:
                    break
                return _("Wait a few seconds before making another clip.")
            made.append(f"{p.label}: {url}")
        if not made:
            raise PlatformError(" · ".join(failed))
        return _("Clip created. ") + " · ".join(made + failed)
