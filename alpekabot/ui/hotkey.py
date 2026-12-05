"""Atajo de teclado global de Windows (RegisterHotKey): funciona aunque la ventana no esté en primer plano."""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, Signal

log = logging.getLogger(__name__)

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
_MODIFIERS = {"ctrl": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "meta": MOD_WIN, "win": MOD_WIN}
HOTKEY_ID = 0xA17E


def parse_hotkey(text: str) -> tuple[int, int] | None:
    """«Ctrl+Alt+Space» → (modificadores, tecla virtual). None si no es válido: hace falta Ctrl o Win, porque
    con solo Shift o Alt un atajo como «Shift+A» bloquearía esa letra en todo Windows."""
    mods, vk = 0, 0
    for part in (p.strip().lower() for p in text.split("+") if p.strip()):
        if part in _MODIFIERS:
            mods |= _MODIFIERS[part]
        elif len(part) == 1 and part.isalnum() and part.isascii():
            vk = ord(part.upper())
        elif part == "space":
            vk = 0x20
        elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= 12:
            vk = 0x70 + int(part[1:]) - 1
        else:
            return None
    return (mods, vk) if mods & (MOD_CONTROL | MOD_WIN) and vk else None


class GlobalHotkey(QObject, QAbstractNativeEventFilter):
    pressed = Signal()

    def __init__(self, parent=None) -> None:
        QObject.__init__(self, parent)
        QAbstractNativeEventFilter.__init__(self)
        self._registered = False
        self._installed = False  # el filtro recorre TODOS los mensajes de Windows: solo existe con un atajo registrado

    def set(self, text: str) -> bool:
        """Registra el atajo (o lo quita con ""). False si no es válido o Windows no lo concede (ya está en uso)."""
        self._unregister()
        if not text:
            return True
        parsed = parse_hotkey(text)
        if parsed is None:
            return False
        self._registered = bool(ctypes.windll.user32.RegisterHotKey(None, HOTKEY_ID, parsed[0] | MOD_NOREPEAT, parsed[1]))
        if not self._registered:
            log.warning("Asistente: Windows no concedió el atajo %s (¿lo usa otro programa?)", text)
            return False
        app = QCoreApplication.instance()
        if app is not None:
            app.installNativeEventFilter(self)
            self._installed = True
        return True

    def _unregister(self) -> None:
        if self._installed:
            app = QCoreApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self)
            self._installed = False
        if self._registered:
            ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)
            self._registered = False

    def nativeEventFilter(self, event_type, message):  # noqa: N802 (Qt)
        if self._registered and bytes(event_type) == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self.pressed.emit()
        return False, 0

    def close(self) -> None:
        self._unregister()
