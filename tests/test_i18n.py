"""Idiomas: el catálogo español está completo, al día y con los mismos marcadores que el original."""

from __future__ import annotations

import gettext
import importlib.util
import json
import re
from pathlib import Path

import pytest
from babel.messages.pofile import read_po

from alpekabot import i18n

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("i18n_tool", ROOT / "scripts" / "i18n.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


@pytest.fixture(autouse=True)
def back_to_spanish():
    yield
    i18n.set_language("es")  # el resto de tests comprueba los textos en español


def _catalog(lang: str):
    with tool.po_path(lang).open("rb") as handle:
        return read_po(handle, locale=lang)


def test_cada_texto_del_codigo_esta_traducido_al_español():
    in_code = {m.id for m in tool.extract() if m.id}
    translated = {m.id for m in _catalog("es") if m.id and m.string}
    assert not (in_code - translated), sorted(in_code - translated)[:10]


def test_marcadores_iguales_y_mo_al_dia():
    mo = gettext.GNUTranslations((tool.po_path("es").with_suffix(".mo")).open("rb"))
    for m in _catalog("es"):
        if not m.id:
            continue
        assert re.findall(r"\{\d*[^}]*\}", m.id) == re.findall(r"\{\d*[^}]*\}", m.string), m.id
        assert mo.gettext(m.id) == m.string, f".mo desactualizado: ejecuta scripts/i18n.py compile ({m.id!r})"


def test_ingles_devuelve_el_texto_y_español_lo_traduce():
    assert i18n.set_language("en") == "en" and i18n._("Save") == "Save"
    assert i18n.set_language("es") == "es" and i18n._("Save") == "Guardar"


def test_idioma_automatico_y_guardado(tmp_path, monkeypatch):
    assert i18n.resolve("xx") in i18n.LANGUAGES and i18n.resolve("en") == "en"
    config = tmp_path / "config.json"
    monkeypatch.setattr(i18n, "CONFIG_FILE", config)
    assert i18n.saved_language() == ""  # sin archivo
    config.write_text(json.dumps({"ui": {"language": "en"}}), encoding="utf-8")
    assert i18n.saved_language() == "en"
    config.write_text("no es json", encoding="utf-8")
    assert i18n.saved_language() == ""
