"""Exportar e importar comandos y ajustes."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from alpekabot.config import AppConfig
from alpekabot.core.event_bus import EventBus
from alpekabot.core.models import EventKind
from alpekabot.features import backup
from alpekabot.features import commands as commands_module
from alpekabot.features.commands import Command, CommandRepository
from alpekabot.features.moderation import ModerationRepository
from alpekabot.features.reactions import Reaction, ReactionRepository, Step
from alpekabot.features.songs import SongRepository
from alpekabot.features.timers import Timer, TimerRepository
from alpekabot.features.youtube import VideoInfo
from alpekabot.storage.database import Database


@pytest.fixture(autouse=True)
def free_reserved_names():
    before = set(commands_module.RESERVED_NAMES)
    yield
    commands_module.RESERVED_NAMES.clear()
    commands_module.RESERVED_NAMES.update(before)


def _bot(db) -> SimpleNamespace:
    bus = EventBus()
    return SimpleNamespace(
        config=AppConfig(), commands=CommandRepository(db, bus), timers=TimerRepository(db, bus),
        moderation=SimpleNamespace(repo=ModerationRepository(db, bus)),
        songs=SimpleNamespace(repo=SongRepository(db, bus)),
        reactions=SimpleNamespace(repo=ReactionRepository(db, bus)), _save_config=lambda: None, keep=bus)


def _fill(bot) -> None:
    bot.commands.add(Command("hola", "Hola $user", cooldown_s=9, aliases=("saludo",)))
    bot.timers.add(Timer("redes", "Sígueme", interval_min=20))
    bot.moderation.repo.word_add("malapalabra")
    bot.songs.repo.blacklist_add("word", "remix")
    bot.songs.repo.backup_add(VideoInfo("dQw4w9WgXcQ", "Una canción", "Canal", "c1", 212))
    bot.reactions.repo.add(Reaction("saludo", EventKind.FOLLOW, steps=(Step("wait", seconds=1),), message="Gracias"))
    bot.config.tts.max_queue = 7


def test_exporta_e_importa_todo_en_otra_instalacion(db, tmp_path):
    a = _bot(db)
    _fill(a)
    path = tmp_path / "copia.json"
    backup.write_file(path, backup.export_data(a, backup.KEYS))

    other = Database(":memory:")
    try:
        b = _bot(other)
        content = backup.read_file(path)
        assert backup.available(content) == list(backup.KEYS)
        lines = backup.import_data(b, content, backup.KEYS, replace_all=False)
        cmd = b.commands.get("hola")
        assert (cmd.response, cmd.cooldown_s, cmd.aliases) == ("Hola $user", 9, ("saludo",))
        assert [t.name for t in b.timers.list_all()] == ["redes"]
        assert [w.pattern for w in b.moderation.repo.words_list()] == ["malapalabra"]
        assert [e.value for e in b.songs.repo.blacklist_list()] == ["remix"]
        assert [s.video_id for s in b.songs.repo.backup_list()] == ["dQw4w9WgXcQ"]
        assert b.reactions.repo.list_all()[0].steps[0].seconds == 1
        assert b.config.tts.max_queue == 7
        assert len(lines) >= len(backup.KEYS)
    finally:
        other.close()


def test_solo_sale_lo_elegido_y_sin_secretos(db):
    bot = _bot(db)
    _fill(bot)
    content = backup.export_data(bot, ["timers"])
    assert list(content["data"]) == ["timers"] and "webhook" not in json.dumps(content).lower()


def test_fusionar_actualiza_y_reemplazar_borra(db):
    bot = _bot(db)
    _fill(bot)
    content = backup.export_data(bot, ["commands", "timers"])
    bot.commands.add(Command("otro", "x"))
    bot.commands.update(Command("hola", "cambiado", id=bot.commands.get("hola").id))

    backup.import_data(bot, content, ["commands"], replace_all=False)
    assert bot.commands.get("hola").response == "Hola $user"   # actualizado
    assert bot.commands.get("otro") is not None                 # no se borra nada

    backup.import_data(bot, content, ["commands"], replace_all=True)
    assert bot.commands.get("otro") is None                     # reemplazar vacía la categoría
    assert len(bot.timers.list_all()) == 1                      # lo no elegido no se toca


def test_archivos_malos_se_rechazan(tmp_path):
    for text in ("no es json", "[]", json.dumps({"app": "otra", "data": {}}),
                 json.dumps({"app": backup.APP, "format": 99, "data": {}})):
        path = tmp_path / "x.json"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(ValueError):
            backup.read_file(path)


def test_elementos_invalidos_se_saltan_sin_romper(db):
    bot = _bot(db)
    content = {"app": backup.APP, "format": 1, "data": {"timers": {"items": [
        {"name": "ok", "message": "m", "interval_min": 5, "min_lines": 0, "platforms": "twitch", "enabled": True},
        {"name": "mal"}, "basura", {"name": "x", "message": "m", "interval_min": 99999, "min_lines": 0,
                                    "platforms": "twitch", "enabled": True}]}}}
    (line,) = backup.import_data(bot, content, ["timers"], replace_all=False)
    assert [t.name for t in bot.timers.list_all()] == ["ok"] and "1 añadidos" in line and "2 saltados" in line
