import sqlite3

import pytest

from alpekabot.core.util import same_token
from alpekabot.storage import database
from alpekabot.storage.database import Database


def test_same_token_acepta_no_ascii_sin_lanzar():
    assert same_token("abc", "abc") and not same_token("ñ", "abc")


def test_migracion_fallida_no_deja_cambios(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    monkeypatch.setattr(database, "_MIGRATIONS", ["CREATE TABLE a (x);", "CREATE TABLE b (x); CREATE TABLE b (x);"])
    with pytest.raises(sqlite3.OperationalError):
        Database(path)
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1  # v1 aplicada; v2 entera deshecha
    assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'b'").fetchone() is None
