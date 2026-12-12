import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from alpekabot.config import DiscordConfig
from alpekabot.core.event_bus import EventBus
from alpekabot.core.models import Platform, StreamInfo
from alpekabot.features.discord import AUTHOR_NAME, KINDS, WEBHOOK_RE, DiscordNotifier, build_embed, message_text, sample_values, COLORS, KICK_BANNER

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
URL = "https://discord.com/api/webhooks/123/abc-DEF_1"


class _Client:
    channel_name = "LoonVT"
    channel_url = "https://twitch.tv/loon_vt"
    stream_image_url = "https://img.example/live.jpg"

    async def refresh_stream(self):
        pass


def _notifier(urls=None, config=None):
    """urls: webhook por aviso (por defecto todos tienen uno)."""
    urls = {"live": URL, "clip": URL} if urls is None else urls
    bus = EventBus()
    n = DiscordNotifier(bus, config or DiscordConfig(), {p: _Client() for p in Platform},
                        get_url=urls.get, now=lambda: NOW)
    sent = []

    async def post(key, embed, everyone=False):
        sent.append((key, embed))

    n._post = post
    bus.keep = n  # PySide no mantiene vivo el objeto de un slot
    return bus, sent


def _run(bus, *emits):
    async def go():
        for emit in emits:
            emit(bus)
        await asyncio.sleep(0)

    asyncio.run(go())


def _live(platform, started):
    return StreamInfo(platform, True, "Mi directo", "Minecraft", started)


def test_cada_red_avisa_por_su_webhook_una_vez_y_no_si_ya_llevaba_rato():
    bus, sent = _notifier()
    fresh = _live(Platform.TWITCH, NOW - timedelta(minutes=1))
    kick = _live(Platform.KICK, NOW - timedelta(minutes=2))
    _run(bus, lambda b: b.stream_status.emit(fresh), lambda b: b.stream_status.emit(fresh),  # 2.ª = cambio de título
         lambda b: b.stream_status.emit(kick))
    assert [k for k, _e in sent] == ["live", "live"]  # mismo aviso y webhook, un embed por red
    assert [e["color"] for _k, e in sent] == [COLORS[Platform.TWITCH], COLORS[Platform.KICK]]
    assert sent[0][1]["url"] == "https://twitch.tv/loon_vt" and sent[0][1]["title"] == "Mi directo"

    bus, sent = _notifier()
    _run(bus, lambda b: b.stream_status.emit(_live(Platform.TWITCH, NOW - timedelta(hours=1))))  # app abierta con el directo en marcha
    assert sent == []


def test_avisos_independientes_sin_webhook_o_desactivados():
    bus, sent = _notifier(urls={"clip": URL})  # directo sin webhook
    _run(bus, lambda b: b.stream_status.emit(_live(Platform.TWITCH, NOW)),
         lambda b: b.clip_created.emit(Platform.TWITCH, "https://clips.twitch.tv/X"))
    assert [k for k, _e in sent] == ["clip"] and sent[0][1]["url"] == "https://clips.twitch.tv/X"

    cfg = DiscordConfig(alerts={"clip": {"enabled": False}})
    bus, sent = _notifier(config=cfg)
    _run(bus, lambda b: b.clip_created.emit(Platform.TWITCH, "https://clips.twitch.tv/X"))
    assert sent == []


@pytest.mark.parametrize("text,ok", [(URL, True), ("https://evil.com/api/webhooks/1/a", False),
                                     ("http://discord.com/api/webhooks/1/a", False)])
def test_solo_acepta_webhooks_de_discord(text, ok):
    assert bool(WEBHOOK_RE.match(text)) is ok


def test_embed_con_autor_pie_y_texto_propio():
    kind = KINDS["clip"]
    e = build_embed(kind, Platform.TWITCH, {"text": "Mira $channel: $platform $platform"}, sample_values(Platform.TWITCH), "https://x", NOW)
    assert e["author"]["name"] == AUTHOR_NAME and e["author"]["icon_url"].startswith("https://")
    assert e["footer"]["text"] and e["description"] == "Mira LoonVT: Twitch Twitch\nhttps://example.com" and e["title"]
    assert build_embed(kind, Platform.KICK, {}, sample_values(Platform.KICK), "", NOW)["description"]  # texto de serie


def test_el_enlace_siempre_sale_en_el_texto():
    kind = KINDS["clip"]
    v = {**sample_values(Platform.TWITCH), "url": "https://clips.twitch.tv/X"}
    assert message_text(kind, {"text": "Hola"}, v).endswith("\nhttps://clips.twitch.tv/X")
    assert message_text(kind, {"text": "Mira $url"}, v) == "Mira https://clips.twitch.tv/X"  # sin duplicarlo


def test_everyone_solo_si_esta_activado_en_el_directo():
    for cfg_everyone, expected in ((True, True), (False, False)):
        cfg = DiscordConfig(alerts={"live": {"everyone": cfg_everyone}, "clip": {"everyone": True}})
        bus, sent = _notifier(config=cfg)
        calls = []

        async def post(key, embed, everyone=False):
            calls.append((key, everyone))

        bus.keep._post = post
        _run(bus, lambda b: b.stream_status.emit(_live(Platform.TWITCH, NOW)),
             lambda b: b.clip_created.emit(Platform.TWITCH, "https://clips.twitch.tv/X"))
        assert calls == [("live", expected), ("clip", False)]  # el clip nunca menciona a todos


def test_la_prueba_usa_el_enlace_real_de_cada_red():
    bus, _sent = _notifier()
    posted = []

    async def post(key, embed, everyone=False):
        posted.append(embed)

    bus.keep._post = post
    assert asyncio.run(bus.keep.send_test("live")) is None
    assert len(posted) == 2 and all(e["url"] == "https://twitch.tv/loon_vt" for e in posted)
    assert "LoonVT" in posted[0]["description"] and "https://twitch.tv/loon_vt" in posted[0]["description"]


def test_imagen_del_directo_con_interruptor():
    for image, expected in ((True, {"url": "https://img.example/live.jpg"}), (False, None)):
        bus, sent = _notifier(config=DiscordConfig(alerts={"live": {"image": image}}))
        _run(bus, lambda b: b.stream_status.emit(_live(Platform.TWITCH, NOW)))
        assert sent[0][1].get("image") == expected

    bus, sent = _notifier()  # Kick: banner fijo
    _run(bus, lambda b: b.stream_status.emit(_live(Platform.KICK, NOW)))
    assert sent[0][1]["image"]["url"] == KICK_BANNER


def test_semana_lunes_a_domingo_con_dias_en_descanso_y_sin_cancelados():
    from datetime import date

    from alpekabot.core.models import ScheduleSegment
    monday = date(2026, 12, 14)
    at = lambda d, h: datetime(2026, 12, d, h, tzinfo=timezone.utc).astimezone()  # noqa: E731
    segs = [ScheduleSegment("a", at(16, 12), None, "Minecraft con amigos", "Minecraft"),
            ScheduleSegment("b", at(16, 18), None, "Charla"),
            ScheduleSegment("c", at(17, 12), None, "Cancelado", canceled=True)]
    bus, sent = _notifier(urls={"schedule": URL})
    assert asyncio.run(bus.keep.send_schedule(monday, segs)) is None
    key, embed = sent[0]
    fields = embed["fields"]
    assert key == "schedule" and len(fields) == 7
    assert "14/12 – 20/12" in embed["title"]
    assert "Minecraft con amigos (Minecraft)" in fields[2]["value"] and "Charla" in fields[2]["value"]
    assert fields[0]["value"] == fields[3]["value"] == "Descanso"  # lunes y jueves sin stream; el cancelado no sale

    cfg = DiscordConfig(alerts={"schedule": {"enabled": False}})
    bus, sent = _notifier(urls={"schedule": URL}, config=cfg)
    assert "apagado" in asyncio.run(bus.keep.send_schedule(monday, segs)) and sent == []
