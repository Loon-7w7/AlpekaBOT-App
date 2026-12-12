"""Exportar e importar ajustes, comandos y demás en un archivo JSON; el usuario elige qué.

Reglas acordadas con el usuario:
- Categorías sueltas: comandos, timers, moderación, canciones y un ajuste por cada integración.
- Nunca salen secretos (enlaces de webhook de Discord, clave de YouTube, tokens de cuentas): viven en el keyring.
- Al importar se elige entre «añadir y actualizar» (no borra nada) y «reemplazar» (vacía cada categoría elegida).
- Los ajustes se aplican en el sitio y la app debe reiniciarse para que las páginas los muestren.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, fields, replace
from pathlib import Path

from .. import __version__
from ..config import _from_dict, _migrate_tts
from ..core.models import EventKind, Permission, platforms_from_str, platforms_to_str
from ..i18n import _
from ..storage.database import utc_now_iso
from .commands import Command
from .reactions import Reaction, RewardLink, Step
from .timers import Timer
from .youtube import VideoInfo

log = logging.getLogger(__name__)

APP = "AlpekaBOT"
FORMAT = 1
MAX_FILE_BYTES = 5_000_000  # un respaldo normal pesa unos KB: más es un archivo equivocado

# clave -> nombre en la página; ``bot.config.<clave>`` es la sección de ajustes de cada una
CATEGORIES: tuple[tuple[str, str], ...] = (
    ("commands", _("Commands and their other names")),
    ("timers", _("Timers")),
    ("moderation", _("Moderation (filters and banned words)")),
    ("songs", _("Song requests (rules, blocklist and reserve list)")),
    ("tts", _("Text to voice")),
    ("overlay", _("OBS overlay")),
    ("assistant", _("Voice assistant")),
    ("vtube", _("VTube Studio (settings and reactions)")),
    ("discord", _("Discord messages (texts and switches, not the links)")),
)
KEYS = tuple(key for key, _label in CATEGORIES)


# ------------------------------------------------------------------ exportar
def _command(c: Command) -> dict:
    return {"name": c.name, "response": c.response, "permission": int(c.permission), "cooldown_s": c.cooldown_s,
            "platforms": platforms_to_str(c.platforms), "enabled": c.enabled, "aliases": list(c.aliases)}


def _timer(t: Timer) -> dict:
    return {"name": t.name, "message": t.message, "interval_min": t.interval_min, "min_lines": t.min_lines,
            "platforms": platforms_to_str(t.platforms), "enabled": t.enabled}


def _reaction(r: Reaction) -> dict:
    return {"name": r.name, "trigger": r.trigger.value, "steps": [s.to_dict() for s in r.steps], "message": r.message,
            "cooldown_s": r.cooldown_s, "platforms": platforms_to_str(r.platforms),
            "rewards": [x.to_dict() for x in r.rewards], "min_amount": r.min_amount, "enabled": r.enabled}


def export_data(bot, keys) -> dict:
    """El contenido del archivo con las categorías ``keys`` (las desconocidas se ignoran)."""
    data = {}
    for key in (k for k in KEYS if k in keys):
        section = {"config": asdict(getattr(bot.config, key))} if hasattr(bot.config, key) else {}  # timers: solo BD
        if key == "commands":
            section["custom"] = [_command(c) for c in bot.commands.list_all()]
        elif key == "timers":
            section["items"] = [_timer(t) for t in bot.timers.list_all()]
        elif key == "moderation":
            section["words"] = [{"pattern": w.pattern, "is_regex": w.is_regex} for w in bot.moderation.repo.words_list()]
        elif key == "songs":
            repo = bot.songs.repo
            section["blacklist"] = [{"kind": e.kind, "value": e.value} for e in repo.blacklist_list()]
            section["backup"] = [{"video_id": s.video_id, "title": s.title, "channel": s.channel,
                                  "duration_s": s.duration_s} for s in repo.backup_list()]
        elif key == "vtube":
            section["reactions"] = [_reaction(r) for r in bot.reactions.repo.list_all()]
        data[key] = section
    return {"app": APP, "format": FORMAT, "version": __version__, "created": utc_now_iso(), "data": data}


def write_file(path: str | Path, content: dict) -> None:
    Path(path).write_text(json.dumps(content, indent=2, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------------------------ importar
def read_file(path: str | Path) -> dict:
    """Lee y valida un respaldo. ``ValueError`` con un mensaje para el usuario si no sirve."""
    path = Path(path)
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError(_("This file is too big to be an AlpekaBOT backup."))
        content = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise ValueError(_("The file could not be read.")) from None
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError(_("This is not an AlpekaBOT backup.")) from None
    if not isinstance(content, dict) or content.get("app") != APP or not isinstance(content.get("data"), dict):
        raise ValueError(_("This is not an AlpekaBOT backup."))
    if not isinstance(content.get("format"), int) or content["format"] > FORMAT:
        raise ValueError(_("This backup was made with a newer AlpekaBOT. Update the app first."))
    return content


def available(content: dict) -> list[str]:
    """Las categorías que trae el archivo, en el orden de la página."""
    return [k for k in KEYS if isinstance(content["data"].get(k), dict)]


def _apply_config(current, data: dict) -> None:
    """Pone en ``current`` los valores del archivo SIN cambiar los objetos: los servicios guardan referencias."""
    new = _from_dict(type(current), _migrate_tts(data) if type(current).__name__ == "TtsConfig" else data)
    for f in fields(current):
        old, value = getattr(current, f.name), getattr(new, f.name)
        if isinstance(old, list) and isinstance(value, list):
            old[:] = value
        elif isinstance(old, dict) and isinstance(value, dict):
            old.clear()
            old.update(value)
        else:
            setattr(current, f.name, value)


def _sync(items, build, find, add, update, wipe, replace_all: bool) -> tuple[int, int, int]:
    """Añade o actualiza cada elemento. Devuelve (añadidos, actualizados, saltados)."""
    if replace_all:
        wipe()
    added = updated = skipped = 0
    for raw in items:
        try:
            obj = build(raw)
            old = None if replace_all else find(obj)
            if old is not None:
                update(old, obj)
                updated += 1
            else:
                add(obj)
                added += 1
        except (ValueError, KeyError, TypeError) as exc:
            skipped += 1
            log.warning("Respaldo: se salta un elemento (%s)", type(exc).__name__)
    return added, updated, skipped


def _line(name: str, counts: tuple[int, int, int]) -> str:
    return _("{0}: {1} added, {2} updated, {3} skipped").format(name, *counts)


def import_data(bot, content: dict, keys, replace_all: bool) -> list[str]:
    """Importa las categorías ``keys`` del archivo. Devuelve una línea de resultado por categoría."""
    names = dict(CATEGORIES)
    out: list[str] = []
    data = content["data"]
    for key in (k for k in KEYS if k in keys and isinstance(data.get(k), dict)):
        section = data[key]

        def items(name: str) -> list[dict]:
            found = section.get(name, [])
            return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []

        # primero lo de la base de datos (valida con los nombres reservados de ahora); luego los ajustes
        if key == "commands":
            repo = bot.commands
            out.append(_line(names[key], _sync(
                items("custom"),
                lambda d: Command(name=d["name"], response=d["response"], permission=Permission(int(d["permission"])),
                                  cooldown_s=int(d["cooldown_s"]), platforms=platforms_from_str(d["platforms"]),
                                  enabled=bool(d["enabled"]), aliases=tuple(d.get("aliases", []))),
                lambda c: repo.get(c.name.strip().lstrip("!").lower()),
                repo.add, lambda old, c: repo.update(replace(c, id=old.id)),
                lambda: [repo.delete(c.id) for c in repo.list_all()], replace_all)))
        elif key == "timers":
            repo = bot.timers
            out.append(_line(names[key], _sync(
                items("items"),
                lambda d: Timer(name=d["name"], message=d["message"], interval_min=int(d["interval_min"]),
                                min_lines=int(d["min_lines"]), platforms=platforms_from_str(d["platforms"]),
                                enabled=bool(d["enabled"])),
                lambda t: next((x for x in repo.list_all() if x.name == t.name.strip()), None),
                repo.add, lambda old, t: repo.update(replace(t, id=old.id)),
                lambda: [repo.delete(t.id) for t in repo.list_all()], replace_all)))
        elif key == "moderation":
            repo = bot.moderation.repo
            out.append(_line(_("Banned words"), _sync(
                items("words"), lambda d: (str(d["pattern"]), bool(d["is_regex"])), lambda _w: None,
                lambda w: repo.word_add(*w), None,
                lambda: [repo.word_remove(w.id) for w in repo.words_list()], replace_all)))
        elif key == "songs":
            repo = bot.songs.repo
            out.append(_line(_("Song blocklist"), _sync(
                items("blacklist"), lambda d: (str(d["kind"]), str(d["value"])), lambda _b: None,
                lambda b: repo.blacklist_add(*b), None,
                lambda: [repo.blacklist_remove(e.id) for e in repo.blacklist_list()], replace_all)))
            out.append(_line(_("Reserve list"), _sync(
                items("backup"),
                lambda d: VideoInfo(str(d["video_id"]), str(d["title"]), str(d.get("channel", "")), "",
                                    int(d.get("duration_s", 0))),
                lambda _v: None, repo.backup_add, None,
                lambda: [repo.backup_remove(s.id) for s in repo.backup_list()], replace_all)))
        elif key == "vtube":
            repo = bot.reactions.repo
            out.append(_line(_("VTube Studio reactions"), _sync(
                items("reactions"),
                lambda d: Reaction(name=d["name"], trigger=EventKind(d["trigger"]),
                                   steps=tuple(Step.from_dict(s) for s in d.get("steps", []) if isinstance(s, dict)),
                                   message=d.get("message", ""), cooldown_s=int(d.get("cooldown_s", 0)),
                                   platforms=platforms_from_str(d["platforms"]),
                                   rewards=tuple(RewardLink.from_dict(x) for x in d.get("rewards", [])
                                                 if isinstance(x, dict)),
                                   min_amount=int(d.get("min_amount", 0)), enabled=bool(d.get("enabled", True))),
                lambda r: next((x for x in repo.list_all() if x.name == r.name.strip()), None),
                repo.add, lambda old, r: repo.update(replace(r, id=old.id)),
                lambda: [repo.delete(r.id) for r in repo.list_all()], replace_all)))
        if isinstance(section.get("config"), dict):
            _apply_config(getattr(bot.config, key), section["config"])
            out.append(_("{0}: settings applied").format(names[key]))
    bot._save_config()
    return out
