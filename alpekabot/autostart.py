r"""«Iniciar con Windows»: una entrada en HKCU\...\Run (sin permisos de administrador)."""
from __future__ import annotations

import sys

from .paths import IS_FROZEN

_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_NAME = "AlpekaBOT"
# Solo la versión empaquetada: desde el código no hay un .exe que registrar
AVAILABLE = IS_FROZEN and sys.platform == "win32"


def is_enabled() -> bool:
    if not AVAILABLE:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY) as key:
            winreg.QueryValueEx(key, _NAME)
        return True
    except OSError:
        return False


def set_enabled(on: bool) -> None:
    if not AVAILABLE:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY, 0, winreg.KEY_SET_VALUE) as key:
        if on:
            winreg.SetValueEx(key, _NAME, 0, winreg.REG_SZ, f'"{sys.executable}" --tray')
        else:
            try:
                winreg.DeleteValue(key, _NAME)
            except FileNotFoundError:
                pass
