"""!title, !game, la página «Directo» y las llamadas de Twitch/Kick para cambiar título y categoría."""

from __future__ import annotations

import asyncio

import aiohttp
import aiohttp.web
import pytest
from conftest import FakeBot, FakeClient, msg

from alpekabot.core.models import AccountRole, Category, ConnectionState, Permission, Platform, StreamInfo
from alpekabot.features import commands as commands_module
from alpekabot.features.commands import CommandRepository, CommandService
from alpekabot.features.stream_control import StreamControl, best_category
from alpekabot.platforms.base import PlatformError

MOD = ("moderator",)


def run(coro):
    return asyncio.run(coro)


class StreamClient(FakeClient):
    """FakeClient que además busca categorías y cambia título/categoría."""

    def __post_init__(self):
        super().__post_init__()
        self.catalog = [Category(self.platform, "1", "Minecraft Dungeons"), Category(self.platform, "2", "Minecraft")]
        self.updates: list[tuple[str | None, Category | None]] = []
        self.fail: str | None = None
        self.on_refresh: str | None = None  # "live" = al reconsultar ya está en directo; "fail" = error

    async def refresh_stream(self):
        if self.on_refresh == "fail":
            raise PlatformError("sin respuesta")
        if self.on_refresh == "live":
            self.stream_info = StreamInfo(self.platform, True, self.stream_info.title, self.stream_info.game)

    @property
    def state(self):
        return ConnectionState.CONNECTED if self.is_connected else ConnectionState.DISCONNECTED

    async def search_categories(self, query, limit=10):
        return [c for c in self.catalog if query.lower() in c.name.lower()][:limit]

    async def create_clip(self):  # como PlatformClient por defecto (Kick)
        raise PlatformError(f"{self.platform.label} no permite crear clips desde bots")

    async def update_stream(self, title=None, category=None):
        if self.fail:
            raise PlatformError(self.fail)
        self.updates.append((title, category))
        info = self.stream_info
        self.stream_info = StreamInfo(self.platform, info.is_live, title or info.title,
                                      category.name if category else info.game)


@pytest.fixture(autouse=True)
def free_reserved_names():
    before = set(commands_module.RESERVED_NAMES)
    yield
    commands_module.RESERVED_NAMES.clear()
    commands_module.RESERVED_NAMES.update(before)


@pytest.fixture
def env(db):
    bot = FakeBot()
    bot.platforms[Platform.TWITCH] = StreamClient(Platform.TWITCH)
    bot.platforms[Platform.KICK] = StreamClient(Platform.KICK)
    bot.stream = StreamControl(bot.platforms)
    service = CommandService(bot, CommandRepository(db, bot.bus))
    bot.stream.register_commands(service)
    return bot, service


def handle(service, text, badges=(), platform=Platform.TWITCH):
    return run(service.handle(msg(text, badges=badges, platform=platform)))


# ---------------------------------------------------------------- lógica
def test_best_category_prefiere_la_exacta_y_si_no_la_primera():
    found = [Category(Platform.TWITCH, "1", "Minecraft Dungeons"), Category(Platform.TWITCH, "2", "MINECRAFT")]
    assert best_category("minecraft", found).id == "2"
    assert best_category("mine", found).id == "1"
    assert best_category("x", []) is None


def test_ver_titulo_y_categoria_cualquiera(env):
    bot, service = env
    assert handle(service, "!title") == "Título en Twitch: Título"
    assert handle(service, "!game", platform=Platform.KICK) == "Categoría en Kick: Juego"
    assert handle(service, "!title kick") == "Título en Kick: Título"


def test_un_viewer_no_puede_cambiar(env):
    bot, service = env
    assert handle(service, "!title Nuevo título") is None
    assert bot.platforms[Platform.TWITCH].updates == []


def test_mod_cambia_el_titulo_en_las_dos(env):
    bot, service = env
    reply = handle(service, "!title Jugando con   viewers", MOD)
    assert reply == "Título cambiado en Twitch y Kick."
    for p in Platform:
        assert bot.platforms[p].updates == [("Jugando con viewers", None)]
    assert bot.sent == [(Platform.TWITCH, reply)]


def test_prefijo_cambia_solo_una_plataforma(env):
    bot, service = env
    assert handle(service, "!title TWITCH Solo aquí", MOD) == "Título cambiado en Twitch."
    assert bot.platforms[Platform.KICK].updates == []


def test_prefijo_de_plataforma_desconectada(env):
    bot, service = env
    bot.platforms[Platform.KICK].is_connected = False
    assert handle(service, "!game kick Minecraft", MOD) == "Kick no está conectado."
    # sin prefijo: solo las conectadas
    assert handle(service, "!game minecraft", MOD) == "Categoría: Minecraft (Twitch)."


def test_game_usa_la_exacta_o_la_primera(env):
    bot, service = env
    assert handle(service, "!game minecraft", MOD) == "Categoría: Minecraft (Twitch y Kick)."
    assert handle(service, "!game twitch dungeons", MOD) == "Categoría: Minecraft Dungeons (Twitch)."
    assert bot.platforms[Platform.TWITCH].updates[-1][1].id == "1"


def test_game_sin_resultados_y_fallo_parcial(env):
    bot, service = env
    assert handle(service, "!game zzz", MOD).startswith("No se pudo cambiar.")
    bot.platforms[Platform.KICK].fail = "Kick rechazó el cambio"
    reply = handle(service, "!title Hola", MOD)
    assert reply == "Título cambiado en Twitch. No se pudo en Kick: Kick rechazó el cambio"


def test_comandos_solo_cambian_en_directo_y_la_pagina_siempre(env):
    bot, service = env
    kick = bot.platforms[Platform.KICK]
    kick.stream_info = StreamInfo(Platform.KICK, is_live=False, title="Viejo")
    reply = handle(service, "!title Hola", MOD)
    assert reply == "Título cambiado en Twitch. No se pudo en Kick: no está en directo"
    assert kick.updates == []
    assert handle(service, "!game kick minecraft", MOD) == "No se pudo cambiar. Kick: no está en directo"
    assert handle(service, "!title kick") == "Título en Kick: Viejo"  # consultar funciona sin directo
    assert run(bot.stream.set_title("Preparado", [Platform.KICK])) == {Platform.KICK: None}  # página


def test_reconsulta_antes_de_rechazar(env):
    bot, service = env
    kick = bot.platforms[Platform.KICK]
    kick.stream_info = StreamInfo(Platform.KICK, is_live=False)
    kick.on_refresh = "live"  # el directo acaba de empezar
    assert handle(service, "!title kick Hola", MOD) == "Título cambiado en Kick."
    kick.stream_info = StreamInfo(Platform.KICK, is_live=False)
    kick.on_refresh = "fail"
    assert handle(service, "!title kick Hola", MOD) == \
        "No se pudo cambiar. Kick: no pude comprobar si está en directo"


def test_desactivar_title_lo_silencia(env):
    bot, service = env
    service.set_enabled("title", False, save=False)
    assert handle(service, "!title Hola", MOD) is None


# ------------------------------------------------------------------ Twitch
class _AsyncList:
    def __init__(self, items):
        self._items = items

    def __aiter__(self):
        async def gen():
            for i in self._items:
                yield i
        return gen()


class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _twitch_client():
    from alpekabot.core.event_bus import EventBus
    from alpekabot.core.models import AccountInfo
    from alpekabot.platforms.twitch.client import TwitchClient

    class FakeApi:
        def __init__(self):
            self.modified = []

        def get_games(self, names):
            return _AsyncList([_Obj(id="27471", name="Minecraft")] if names == ["minecraft"] else [])

        def search_categories(self, query, first=20):
            return _AsyncList([_Obj(id="9", name="Minecraft Dungeons"), _Obj(id="27471", name="Minecraft")])

        async def modify_channel_information(self, broadcaster_id, game_id=None, title=None):
            self.modified.append((broadcaster_id, game_id, title))
            return True

    c = TwitchClient(None, EventBus())
    c._streamer_api = FakeApi()
    c.streamer = AccountInfo(Platform.TWITCH, AccountRole.STREAMER, "100", "loon_vt", "loon_vt")
    c._state = ConnectionState.CONNECTED

    async def no_poll():
        return None
    c._poll_stream = no_poll
    return c


def test_twitch_busca_exacta_primero_sin_repetir():
    c = _twitch_client()
    found = run(c.search_categories("minecraft"))
    assert [x.id for x in found] == ["27471", "9"]


def test_twitch_update_stream():
    from alpekabot.platforms.twitch.client import MAX_TITLE_LEN
    c = _twitch_client()
    run(c.update_stream(title=" Hola ", category=Category(Platform.TWITCH, "27471", "Minecraft")))
    assert c._streamer_api.modified == [("100", "27471", "Hola")]
    with pytest.raises(PlatformError):
        run(c.update_stream(title="x" * (MAX_TITLE_LEN + 1)))
    with pytest.raises(PlatformError):
        run(c.update_stream(title="   "))


def test_scopes_nuevos():
    from twitchAPI.type import AuthScope

    from alpekabot.platforms.kick import auth as kick_auth
    from alpekabot.platforms.twitch import auth as twitch_auth
    assert AuthScope.CHANNEL_MANAGE_BROADCAST in twitch_auth.SCOPES[AccountRole.STREAMER]
    assert "channel:write" in kick_auth.SCOPES[AccountRole.STREAMER]


# -------------------------------------------------------------------- Kick
def test_kick_api_busca_v1_y_cae_a_v2_y_actualiza(monkeypatch):
    from alpekabot.platforms.kick import api as kick_api

    rec = {"v1": 0, "v2": [], "patch": []}

    async def h_v1(r):
        rec["v1"] += 1
        return aiohttp.web.json_response({"message": "gone"}, status=404)

    async def h_v2(r):
        rec["v2"].append(r.query.get("name"))
        return aiohttp.web.json_response({"data": [{"id": 5, "name": "Just Chatting"}], "message": "",
                                          "pagination": {"next_cursor": ""}})

    async def h_patch(r):
        rec["patch"].append((r.headers["Authorization"], await r.json()))
        return aiohttp.web.Response(status=204)

    app = aiohttp.web.Application()
    app.router.add_get("/public/v1/categories", h_v1)
    app.router.add_get("/public/v2/categories", h_v2)
    app.router.add_patch("/public/v1/channels", h_patch)

    async def main():
        runner = aiohttp.web.AppRunner(app)
        await runner.setup()
        await aiohttp.web.TCPSite(runner, "127.0.0.1", 0).start()
        monkeypatch.setattr(kick_api, "API_BASE", f"http://127.0.0.1:{runner.addresses[0][1]}/public/v1/")
        api = kick_api.KickAPI()
        try:
            found = await api.search_categories("tok", "just chatting")
            await api.update_channel("tok", title="Hola", category_id="5")
            await api.update_channel("tok")  # nada que cambiar: no llama
        finally:
            await api.close()
            await runner.cleanup()
        return found

    found = run(main())
    assert found == [{"id": 5, "name": "Just Chatting"}]
    assert rec["v1"] == 1 and rec["v2"] == ["just chatting"]
    assert rec["patch"] == [("Bearer tok", {"stream_title": "Hola", "category_id": 5})]


def _named(name):
    async def fn(*a):
        return None
    fn.__name__ = name
    return fn


def test_kick_client_ordena_la_exacta_primero():
    from alpekabot.core.event_bus import EventBus
    from alpekabot.core.models import AccountInfo
    from alpekabot.platforms.kick.client import KickClient

    c = KickClient.__new__(KickClient)
    c._bus = EventBus()
    c._state = ConnectionState.CONNECTED
    c.stream_info = StreamInfo(Platform.KICK)
    c.streamer = AccountInfo(Platform.KICK, AccountRole.STREAMER, "100", "loonvt", "LoonVT")
    calls = []

    async def fake_call(role, fn, *args):
        calls.append((role, fn.__name__, args))
        if fn.__name__ == "search_categories":
            return [{"id": 1, "name": "Minecraft Dungeons"}, {"id": 2, "name": "Minecraft"}]
        return None

    async def no_refresh():
        return None
    c._call = fake_call
    c.refresh_stream = no_refresh
    c._api = _Obj(search_categories=_named("search_categories"), update_channel=_named("update_channel"))
    assert [x.id for x in run(c.search_categories("minecraft"))] == ["2", "1"]
    run(c.update_stream(title="Hola", category=Category(Platform.KICK, "2", "Minecraft")))
    assert calls[-1] == (AccountRole.STREAMER, "update_channel", ("Hola", "2"))


# --------------------------------------------------------------------- UI
def test_pagina_directo_aplica_y_muestra(env):
    from alpekabot.ui.stream_tab import StreamTab
    bot, _service = env
    page = StreamTab(bot)
    assert page._status[Platform.TWITCH].title_label.full_text() == "Título"
    run(page.apply_title("Nuevo", [Platform.TWITCH]))
    assert bot.platforms[Platform.TWITCH].updates == [("Nuevo", None)]
    assert page._result.text() == "Título cambiado en Twitch."
    page.refresh()
    assert page._status[Platform.TWITCH].title_label.full_text() == "Nuevo"

    bot.platforms[Platform.KICK].fail = "sin permiso"
    run(page.apply_category("minecraft", [Platform.TWITCH, Platform.KICK]))
    assert page._result.text() == "Categoría: Minecraft (Twitch).\nKick: sin permiso"
    assert page._game_edit.text() == "Minecraft"


def test_pagina_directo_sin_conexion_desactiva(env):
    from alpekabot.ui.stream_tab import StreamTab
    bot, _service = env
    for c in bot.platforms.values():
        c.is_connected = False
    page = StreamTab(bot)
    assert not page._apply_title.isEnabled()
    page._title_edit.setText("x")
    page._on_apply_title()
    assert page._result.text() == "Elige al menos una plataforma conectada."


def test_pagina_directo_muestra_espectadores_y_tiempo(env):
    from datetime import datetime, timedelta, timezone

    from alpekabot.ui.stream_tab import StreamTab
    bot, _service = env
    started = datetime.now(timezone.utc) - timedelta(hours=1, minutes=2, seconds=3)
    bot.platforms[Platform.TWITCH].stream_info = StreamInfo(Platform.TWITCH, True, "T", "G", started, 1200)
    bot.platforms[Platform.KICK].stream_info = StreamInfo(Platform.KICK, True, "T", "G", started, None)  # Kick no dijo
    page = StreamTab(bot)
    assert page._kpi_viewers._value.text() == "1,200"       # los que no informan no suman
    assert page._kpi_time._value.text().startswith("1:02:")
    assert page._kpi_live._value.text() == "2/2"
    assert page._status[Platform.TWITCH].clip_btn.isEnabled()
    assert StreamInfo(Platform.TWITCH).uptime_clock == "—"  # sin directo no hay reloj


# -------------------------------------------------------------------- !clip
SUB = ("subscriber",)
def _clip_env(env, clock):
    bot, service = env
    bot.stream._clock = clock
    tw = bot.platforms[Platform.TWITCH]
    tw.clips = []

    async def create_clip():
        tw.clips.append(1)
        return "https://clips.twitch.tv/Abc"

    tw.create_clip = create_clip
    return bot, service, tw


def test_clip_en_directo_con_cooldown(env):
    from conftest import FakeClock
    clock = FakeClock()
    bot, service, tw = _clip_env(env, clock)
    assert handle(service, "!clip", badges=SUB) == "@pepe Clip creado: https://clips.twitch.tv/Abc"
    assert handle(service, "!clip", badges=SUB) is None  # cooldown global de 30 s
    clock.advance(31)
    assert handle(service, "!clip", badges=SUB).startswith("@pepe Clip creado")
    assert len(tw.clips) == 2


def test_clip_fuera_de_directo_y_en_kick(env):
    from conftest import FakeClock
    bot, service, tw = _clip_env(env, FakeClock())
    tw.stream_info = StreamInfo(Platform.TWITCH, is_live=False)
    assert handle(service, "!clip", badges=SUB) == "@pepe No se pudo crear el clip: no está en directo"
    assert tw.clips == []
    assert "no permite crear clips" in handle(service, "!clip", badges=SUB, platform=Platform.KICK)


def test_clip_no_lo_crea_un_viewer_sin_rango(env):
    from conftest import FakeClock
    bot, service, tw = _clip_env(env, FakeClock())
    bot.stream.set_clip_permission(Permission.SUBSCRIBER)
    assert handle(service, "!clip") is None and tw.clips == []


def test_clip_por_defecto_lo_usa_cualquiera(env):
    from conftest import FakeClock
    bot, service, tw = _clip_env(env, FakeClock())
    assert handle(service, "!clip").startswith("@pepe Clip creado")  # sin rango
    assert bot.stream._config.clip_permission == 0


# ------------------------------------------------------- calendario de streams
def _segments():
    from datetime import datetime, timedelta, timezone

    from alpekabot.core.models import ScheduleSegment
    soon = datetime.now(timezone.utc) + timedelta(days=1)
    return [
        ScheduleSegment("c", soon + timedelta(days=2), soon + timedelta(days=2, hours=2), "Cancelado", "X", False, True),
        ScheduleSegment("b", soon + timedelta(days=1), soon + timedelta(days=1, hours=2), "Segundo", "", True),
        ScheduleSegment("a", soon, soon + timedelta(hours=2), "Primero", "Minecraft"),
    ]


def test_schedule_comando_cita_los_proximos_sin_los_cancelados(env):
    bot, service = env

    async def schedule_list():
        return _segments()
    bot.platforms[Platform.TWITCH].schedule_list = schedule_list
    reply = handle(service, "!schedule", platform=Platform.KICK)  # se ve igual desde Kick
    assert reply.startswith("Próximos streams: ")
    assert reply.index("Primero (Minecraft)") < reply.index("Segundo")
    assert "Cancelado" not in reply


def test_schedule_comando_sin_streams_o_sin_twitch(env):
    bot, service = env

    async def empty():
        return []
    bot.platforms[Platform.TWITCH].schedule_list = empty
    assert handle(service, "!schedule") == "Todavía no hay streams planeados."
    bot.platforms[Platform.TWITCH].is_connected = False
    assert handle(service, "!schedule") == "El calendario de streams no está disponible ahora."


def test_twitch_calendario_lee_crea_edita_y_borra():
    from datetime import datetime, timedelta, timezone

    from alpekabot.platforms.twitch.client import SCHEDULE_MAX_MINUTES

    class SchedApi:
        def __init__(self):
            self.calls = []

        async def get_channel_stream_schedule(self, broadcaster_id, start_time=None, first=20):
            start = datetime(2030, 1, 1, 20, tzinfo=timezone.utc)
            return _AsyncList([
                _Obj(id="s1", start_time=start, end_time=start + timedelta(hours=2), title=None,
                     canceled_until=None, category=_Obj(id="1", name="Minecraft"), is_recurring=True),
                _Obj(id="s2", start_time=start, end_time=start, title="T", canceled_until=start, category=None,
                     is_recurring=False)])

        async def create_channel_stream_schedule_segment(self, *args):
            self.calls.append(("create", args))

        async def update_channel_stream_schedule_segment(self, *args):
            self.calls.append(("update", args))

        async def delete_channel_stream_schedule_segment(self, *args):
            self.calls.append(("delete", args))

    c = _twitch_client()
    c._streamer_api = api = SchedApi()
    first, second = run(c.schedule_list())
    assert (first.id, first.title, first.category, first.recurring, first.canceled) == ("s1", "", "Minecraft", True, False)
    assert (second.category, second.canceled) == ("", True)

    start = datetime(2030, 1, 2, 18, tzinfo=timezone.utc)
    run(c.schedule_create(start, 90, " Hola ", Category(Platform.TWITCH, "27471", "Minecraft"), True))
    kind, args = api.calls[-1]
    assert (args[0], args[1], args[3], args[4], args[5], args[6]) == ("100", start, True, "90", "27471", "Hola")
    assert args[2]  # nombre de zona horaria

    run(c.schedule_update("s1", canceled=True))
    assert api.calls[-1][1] == ("100", "s1", None, None, None, None, True, None)
    run(c.schedule_delete("s1"))
    assert api.calls[-1] == ("delete", ("100", "s1"))
    for bad in (29, SCHEDULE_MAX_MINUTES + 1):
        with pytest.raises(PlatformError):
            run(c.schedule_create(start, bad, "x", None, False))


def test_pagina_directo_abre_el_calendario(env):
    from alpekabot.ui.stream_tab import StreamTab
    bot, _service = env
    page = StreamTab(bot)
    assert page._stack.currentIndex() == 0
    view = page._stack.widget(1)
    view._segments = _segments()
    view._render()
    cells = [view._grid.itemAt(i).widget() for i in range(view._grid.count())]
    assert sum(1 for c in cells if hasattr(c, 'box')) == 42  # 6 semanas de 7 días
    from PySide6.QtWidgets import QPushButton
    assert len([b for c in cells if hasattr(c, 'box') for b in c.findChildren(QPushButton)]) == 3
    page._stack.setCurrentIndex(1)
    assert page._stack.currentIndex() == 1
