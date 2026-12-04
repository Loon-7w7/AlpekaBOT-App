"""Catálogos de idiomas (gettext) con Babel.

    python scripts/i18n.py update    # busca los textos _("…") del código y actualiza alpekabot.pot y los .po
    python scripts/i18n.py compile   # genera los .mo que usa la app (se hace antes de empaquetar)
    python scripts/i18n.py check     # lista lo que falta traducir (sale con error si falta algo)

Los textos del código están en inglés sencillo; en ``locales/es`` va su traducción. Para añadir un idioma:
crear su carpeta ``locales/<código>/LC_MESSAGES``, añadir el código a ``i18n.LANGUAGES`` y ejecutar ``update``.
"""

from __future__ import annotations

import sys
from pathlib import Path

from babel.messages import Catalog
from babel.messages.extract import extract_from_dir
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po, write_po

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "alpekabot"
LOCALES = PACKAGE / "locales"
DOMAIN = "alpekabot"
KEYWORDS = {"_": None, "ngettext": (1, 2)}


def extract() -> Catalog:
    catalog = Catalog(domain=DOMAIN, project="AlpekaBOT", charset="utf-8")
    for filename, lineno, message, comments, _ctx in extract_from_dir(
        PACKAGE, method_map=[("**.py", "python")], keywords=KEYWORDS, comment_tags=["i18n:"]
    ):
        catalog.add(message, locations=[(f"alpekabot/{filename}".replace("\\", "/"), lineno)],
                    auto_comments=comments)
    return catalog


def po_path(lang: str) -> Path:
    return LOCALES / lang / "LC_MESSAGES" / f"{DOMAIN}.po"


def languages() -> list[str]:
    return sorted(p.parent.parent.name for p in LOCALES.glob(f"*/LC_MESSAGES/{DOMAIN}.po"))


def update() -> None:
    template = extract()
    LOCALES.mkdir(exist_ok=True)
    with (LOCALES / f"{DOMAIN}.pot").open("wb") as handle:
        write_po(handle, template, width=110)
    for lang in languages():
        path = po_path(lang)
        with path.open("rb") as handle:
            catalog = read_po(handle, locale=lang, domain=DOMAIN)
        catalog.update(template, no_fuzzy_matching=True)
        with path.open("wb") as handle:
            write_po(handle, catalog, width=110)
        print(f"{lang}: {len(catalog)} textos")


def compile_all() -> None:
    for lang in languages():
        with po_path(lang).open("rb") as handle:
            catalog = read_po(handle, locale=lang, domain=DOMAIN)
        with po_path(lang).with_suffix(".mo").open("wb") as handle:
            write_mo(handle, catalog)
        print(f"{lang}: .mo listo")


def missing(lang: str) -> list[str]:
    with po_path(lang).open("rb") as handle:
        catalog = read_po(handle, locale=lang, domain=DOMAIN)
    return [m.id if isinstance(m.id, str) else m.id[0] for m in catalog
            if m.id and (not m.string or m.fuzzy or (isinstance(m.string, tuple) and not all(m.string)))]


def check() -> int:
    bad = 0
    for lang in languages():
        todo = missing(lang)
        bad += len(todo)
        for text in todo:
            print(f"[{lang}] falta: {text!r}")
    print("Todo traducido." if not bad else f"Faltan {bad} traducciones.")
    return 1 if bad else 0


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "update":
        update()
    elif command == "compile":
        compile_all()
    elif command == "check":
        sys.exit(check())
    else:
        sys.exit(__doc__)
