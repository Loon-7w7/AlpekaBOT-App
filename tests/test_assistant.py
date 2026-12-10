"""Asistente de voz: interpretar lo dicho y ejecutar las tres órdenes (sin audio)."""

import asyncio
from types import SimpleNamespace as NS

import pytest

from alpekabot.config import AssistantConfig
from alpekabot.core.models import Platform
from alpekabot.features.assistant import CATEGORY, CLIP, MUSIC, AssistantService, parse
from alpekabot.platforms.base import PlatformError


def cfg(**kw):
    return AssistantConfig(**kw)


@pytest.mark.parametrize("text, kind, name", [
    ("Alpeka, cambia la categoría a Minecraft", CATEGORY, "Minecraft"),
    ("oye alpaca cambia el juego a Just Chatting", CATEGORY, "Just Chatting"),  # Whisper escribe «alpaca»
    ("Alpeka saca un clip", CLIP, ""),
    ("alpeka pon musica Despacito", MUSIC, "Despacito"),
    ("Alpeka, change the category to Valorant", CATEGORY, "Valorant"),
    ("Alpeka siguiente canción", "skip", ""),
    ("alpeka pausa la música", "pause", ""),
    ("Alpeka, sigue la música", "resume", ""),
    ("Alpeka, canción anterior", "previous", ""),
    ("Alpeka, qué suena", "now_playing", ""),
    ("Alpeka, sube el volumen", "volume_up", ""),
    ("Alpeka, volumen 30", "volume_set", "30"),
    ("Alpeka, vacía la cola", "clear_queue", ""),
    ("Alpeka, guarda la canción", "favorite", ""),
    ("Alpeka, calla el TTS", "silence_tts", ""),
    ("Alpeka, cambia el título a Jugando con amigos", "title", "Jugando con amigos"),
])
def test_parse_understands_the_three_orders(text, kind, name):
    order = parse(text, cfg())
    assert (order.kind, order.name) == (kind, name)


def test_parse_ignores_speech_without_wake_word_unless_forced():
    assert parse("saca un clip ahora mismo", cfg()) is None
    assert parse("saca un clip", cfg(), forced=True).kind == CLIP
    assert parse("alpeka dime algo", cfg()).kind is None  # se activó pero no se entendió


def test_custom_wake_word_and_phrases():
    c = cfg(wake_word="oye bot", phrases={"clip": ["guarda eso"]})
    assert parse("Oye bot, guarda eso", c).kind == CLIP
    assert parse("oye bot saca un clip", c).kind is None  # la frase de fábrica se reemplazó
    assert parse("alpeka guarda eso", c) is None


class FakeStream:
    def __init__(self, platforms=(Platform.TWITCH,)):
        self.platforms, self.categories, self.clips = list(platforms), [], 0

    def connected(self):
        return self.platforms

    async def set_category(self, name, platforms):
        self.categories.append(name)
        return {p: None for p in platforms}, {p: NS(name=name) for p in platforms}

    async def make_clip(self, p):
        self.clips += 1
        if p is Platform.KICK:
            raise PlatformError("it is not live")
        return "https://clips.twitch.tv/x"

    @staticmethod
    def _summary(results, ok):
        return ok


class FakeSongs:
    def __init__(self):
        self.asked = []

    status = NS(current=NS(title="Despacito", video_id="v1"))
    config = NS(volume=50)
    repo = NS(queue_clear_pending=lambda: 3)
    paused = False
    favorites: list = []

    def previous(self):
        return NS(title="Anterior")

    def play(self):
        self.paused = False

    def set_volume(self, value):
        self.config.volume = max(0, min(100, value))
        return self.config.volume

    def is_favorite(self, video_id):
        return video_id in self.favorites

    def toggle_favorite(self, song):
        self.favorites.append(song.video_id)

    def skip(self):
        return self.status.current

    def pause(self):
        self.paused = True

    async def add_from_app(self, query, who, platform):
        self.asked.append((query, who, platform))
        return NS(title="Despacito")


def service(bot, stream=None):
    songs = FakeSongs()
    stream = stream or FakeStream()
    return AssistantService(bot.bus, cfg(), stream, songs, lambda: ("Loon", Platform.TWITCH)), stream, songs


def test_handle_runs_each_order(bot):
    svc, stream, songs = service(bot)
    events = []
    bot.bus.assistant_event.connect(lambda text, kind: events.append(kind))
    assert "Minecraft" in asyncio.run(svc.handle("alpeka cambia la categoría a Minecraft"))
    assert stream.categories == ["Minecraft"]
    assert "clips.twitch.tv" in asyncio.run(svc.handle("alpeka saca un clip"))
    asyncio.run(svc.handle("alpeka pon música Despacito"))
    assert songs.asked == [("Despacito", "Loon", Platform.TWITCH)]
    assert "Despacito" in asyncio.run(svc.handle("alpeka siguiente canción"))
    asyncio.run(svc.handle("alpeka pausa la música"))
    assert songs.paused
    assert asyncio.run(svc.handle("hola qué tal")) is None
    assert events == ["ok"] * 5


def test_handle_reports_problems_instead_of_raising(bot):
    svc, stream, _songs = service(bot, FakeStream([Platform.KICK]))
    assert "not live" in asyncio.run(svc.handle("alpeka saca un clip"))
    stream.platforms = []
    assert asyncio.run(svc.handle("alpeka cambia la categoría a X"))  # sin plataformas: mensaje, no excepción
    assert asyncio.run(svc.handle("alpeka cambia la categoría a"))  # falta el nombre


def test_hotkey_parsing():
    from alpekabot.ui.hotkey import MOD_ALT, MOD_CONTROL, parse_hotkey

    assert parse_hotkey("Ctrl+Alt+Space") == (MOD_CONTROL | MOD_ALT, 0x20)
    assert parse_hotkey("ctrl+f5") == (MOD_CONTROL, 0x74)
    assert parse_hotkey("Space") is None  # sin modificador se comería la tecla
    assert parse_hotkey("Shift+A") is None and parse_hotkey("Alt+1") is None  # bloquearían escribir
    assert parse_hotkey("Ctrl+Ñ") is None


def test_update_and_phrases_are_saved(bot):
    saves = []
    svc = AssistantService(bot.bus, cfg(), FakeStream(), FakeSongs(), lambda: ("Loon", Platform.TWITCH),
                           save_config=lambda: saves.append(1))
    svc.update(wake_word="oye bot", enabled=True)
    svc.set_phrases("clip", [" guarda eso ", ""])
    assert (svc.config.wake_word, svc.config.enabled, svc.config.phrases) == ("oye bot", True, {"clip": ["guarda eso"]})
    svc.set_phrases("clip", [])  # vacío = las de fábrica
    assert svc.config.phrases == {} and len(saves) == 3
    with pytest.raises(ValueError):
        svc.update(port=1)


def test_new_orders_run(bot):
    svc, _stream, songs = service(bot)
    run = lambda text: asyncio.run(svc.handle(text))  # noqa: E731
    assert "60" in run("alpeka sube el volumen")
    assert "50" in run("alpeka baja el volumen")
    assert "30" in run("alpeka volumen treinta") and songs.config.volume == 30
    assert "3" in run("alpeka vacía la cola")
    assert "Despacito" in run("alpeka qué suena")
    assert "Despacito" in run("alpeka guarda la canción") and songs.favorites == ["v1"]
    assert "ya" in run("alpeka guarda la canción").lower() or "already" in run("alpeka guarda la canción").lower()
    assert "Anterior" in run("alpeka canción anterior")


def test_turned_off_order_is_not_understood_and_number_parsing(bot):
    from alpekabot.features.assistant import parse_number

    svc, _stream, _songs = service(bot)
    svc.set_order_enabled("clip", False)
    assert parse("alpeka saca un clip", svc.config).kind is None
    svc.set_order_enabled("clip", True)
    assert parse("alpeka saca un clip", svc.config).kind == CLIP
    assert (parse_number("al 50 por ciento"), parse_number("cien"), parse_number("500"), parse_number("hola")) == (50, 100, 100, None)


def test_assistant_page_list_and_editor_preview(bot):
    from PySide6.QtWidgets import QPushButton

    from alpekabot.ui.assistant_tab import AssistantTab, OrderEditor
    from alpekabot.ui.voice_capture import VoiceAssistant

    svc, _stream, _songs = service(bot)
    page = AssistantTab(svc, VoiceAssistant(svc, bot.bus), bot.bus)
    assert len(page._rows) == len(page._editors) > 10  # noqa: SLF001
    next(b for b in page._rows[2].findChildren(QPushButton) if b.text()).click()  # noqa: SLF001
    assert page._stack.currentWidget() is page._editors["clip"]  # noqa: SLF001
    editor: OrderEditor = page._editors["clip"]  # noqa: SLF001
    editor._try.setText("saca un clip")  # noqa: SLF001
    assert "Make a clip" in editor._result.text() or "Hacer un clip" in editor._result.text()  # noqa: SLF001


def test_beeps_play_only_for_ok_and_error_and_can_be_turned_off(bot):
    import io
    import wave

    from alpekabot.ui.assistant_sounds import TONES, make_wav
    from alpekabot.ui.voice_capture import VoiceAssistant

    with wave.open(io.BytesIO(make_wav(TONES["ok"]))) as w:  # un WAV válido y con la duración de sus notas
        assert w.getnframes() == sum(w.getframerate() * ms // 1000 for _f, ms in TONES["ok"])
    svc, _stream, _songs = service(bot)
    va = VoiceAssistant(svc, bot.bus)
    played = []
    va._sounds.play = played.append  # noqa: SLF001
    for kind in ("ok", "error", "info"):
        bot.bus.assistant_event.emit("x", kind)
    svc.update(sounds=False)
    bot.bus.assistant_event.emit("x", "ok")
    assert played == ["ok", "error"]


def test_sync_without_running_loop_does_not_start_loading(bot):
    """Al construir la ventana aún no corre el bucle: preparar el modelo entonces lo dejaba «cargando» para siempre."""
    from alpekabot.ui.voice_capture import VoiceAssistant

    svc, _stream, _songs = service(bot)
    svc.config.enabled, svc.config.mic_device = True, "mic"
    va = VoiceAssistant(svc, bot.bus)
    va.sync()
    assert va._preparing == "" and va.status != "loading"  # noqa: SLF001


@pytest.mark.parametrize("text, kind", [
    ("al peca, saca un clic", CLIP),           # Whisper parte «alpeka» y escribe «clic»
    ("Alpeca, Sakan Clip.", CLIP),              # junta y cambia letras
    ("Alpeca su velvo lo men.", "volume_up"),
    ("Albeca, Bausa La música.", "pause"),
])
def test_parse_survives_whisper_misspellings(text, kind):
    assert parse(text, cfg()).kind == kind


def test_parse_does_not_trigger_on_normal_speech():
    assert parse("buenas tardes a todos, hoy jugamos otra cosa", cfg()) is None


def test_hotkey_filter_is_only_installed_while_a_shortcut_is_registered(bot):
    from alpekabot.ui.hotkey import GlobalHotkey

    hk = GlobalHotkey()
    assert not hk._installed  # noqa: SLF001
    if hk.set("ctrl+alt+f12"):  # Windows puede negarlo si otro programa lo usa
        assert hk._installed  # noqa: SLF001
        hk.set("")
    assert not hk._installed  # noqa: SLF001
    hk.close()
