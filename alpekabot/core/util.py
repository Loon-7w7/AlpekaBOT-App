"""Utilidades pequeñas compartidas por varios módulos."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Coroutine

_background: set[asyncio.Future] = set()


def same_token(a: str, b: str) -> bool:
    """Compara dos tokens en tiempo constante. Con ``str`` y no-ASCII, ``compare_digest`` lanza TypeError."""
    return secrets.compare_digest(a.encode(), b.encode())


def spawn(coro: Coroutine) -> asyncio.Future:
    """``ensure_future`` que guarda la tarea hasta que acaba: el bucle solo la referencia de forma débil."""
    task = asyncio.ensure_future(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task
