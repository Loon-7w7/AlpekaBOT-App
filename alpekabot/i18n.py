"""Idiomas de la app (gettext). Los textos del código están en inglés sencillo; ``es`` los traduce.

Uso: ``from .i18n import _`` y ``_("Save")``. Con variables: ``_("Hello {0}").format(name)``.
El idioma se elige UNA vez al arrancar (``set_language``); cambiarlo en Ajustes pide reiniciar.
Sin catálogo (inglés) ``_`` devuelve el mismo texto.
"""

from __future__ import annotations

import gettext
import json
import locale
import sys
from pathlib import Path

from .paths import CONFIG_FILE

DOMAIN = "alpekabot"
LOCALES_DIR = Path(__file__).resolve().parent / "locales"
LANGUAGES = {"en": "English", "es": "Español"}  # código -> nombre en su propio idioma
FALLBACK = "en"

_translation: gettext.NullTranslations = gettext.NullTranslations()
_current = FALLBACK


def system_language() -> str:
    """Idioma de Windows si lo tenemos; si no, inglés."""
    name = ""
    if sys.platform == "win32":
        try:
            import ctypes

            buffer = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.GetUserDefaultLocaleName(buffer, len(buffer)):
                name = buffer.value
        except (AttributeError, OSError):
            name = ""
    if not name:
        name = locale.getlocale()[0] or ""
    code = name.replace("-", "_").split("_")[0].lower()
    return code if code in LANGUAGES else FALLBACK


def saved_language() -> str:
    """El idioma guardado en config.json (``""`` = automático), sin cargar toda la configuración."""
    try:
        value = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))["ui"]["language"]
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    return value if isinstance(value, str) else ""


def resolve(setting: str) -> str:
    """``""`` (automático) o un código elegido -> un código que existe."""
    return setting if setting in LANGUAGES else system_language()


def set_language(setting: str = "") -> str:
    """Carga el idioma y devuelve el código usado."""
    global _translation, _current
    code = resolve(setting)
    _translation = gettext.translation(DOMAIN, str(LOCALES_DIR), languages=[code], fallback=True)
    _current = code
    return code


def current() -> str:
    return _current


def _(message: str) -> str:
    return _translation.gettext(message)


def ngettext(singular: str, plural: str, n: int) -> str:
    return _translation.ngettext(singular, plural, n)
