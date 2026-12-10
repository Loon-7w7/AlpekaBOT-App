"""Fotos de perfil del chat: solo direcciones de Twitch y Kick, se guardan en disco y se piden en grupo."""

import asyncio
import os
import time

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage

from alpekabot.core.models import ChatMessage, Platform
from alpekabot.platforms.kick.client import chat_message_from_payload
from alpekabot.ui import chat_avatars
from alpekabot.ui.chat_avatars import ChatAvatars, safe_url


def png_bytes() -> bytes:
    image = QImage(300, 300, QImage.Format_RGB32)
    image.fill(QColor("#9146ff"))
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


class FakeTwitch:
    def __init__(self):
        self.asked: list[list[str]] = []

    async def profile_images(self, ids):
        self.asked.append(list(ids))
        return {i: f"https://static-cdn.jtvnw.net/jtv_user_pictures/{i}.png" for i in ids}


def msg(platform, user_id, url=""):
    return ChatMessage(platform, "m", "c", user_id, "u", "U", "hola", avatar_url=url)


def test_safe_url_solo_twitch_y_kick():
    assert safe_url("https://static-cdn.jtvnw.net/a.png")
    assert safe_url("https://files.kick.com/images/user/1/a.webp")
    assert not safe_url("http://files.kick.com/a.png")          # sin https
    assert not safe_url("https://evilkick.com/a.png")            # otro dominio parecido
    assert not safe_url("https://kick.com.evil.net/a.png")
    assert not safe_url("")


def test_kick_trae_la_foto_en_el_mensaje():
    payload = {"message_id": "1", "content": "hola", "broadcaster": {"user_id": 9},
               "sender": {"user_id": 5, "username": "Ana", "profile_picture": "https://files.kick.com/p.png"}}
    assert chat_message_from_payload(payload).avatar_url == "https://files.kick.com/p.png"


def test_pide_en_grupo_descarga_guarda_y_reutiliza(qt_app, tmp_path, monkeypatch):
    downloads = []

    async def fake_download(url):
        downloads.append(url)
        return png_bytes()

    monkeypatch.setattr(chat_avatars, "download_image", fake_download)
    twitch = FakeTwitch()
    avatars = ChatAvatars({Platform.TWITCH: twitch}, lambda: True, tmp_path)
    avatars.request(msg(Platform.TWITCH, "11"))
    avatars.request(msg(Platform.TWITCH, "12"))
    avatars.request(msg(Platform.TWITCH, "11"))                    # repetido: no se pide dos veces
    avatars.request(msg(Platform.KICK, "7", "https://files.kick.com/p.png"))
    avatars.request(msg(Platform.KICK, "8", "https://evil.example/p.png"))  # no es de Kick: se ignora
    avatars.request(msg(Platform.TWITCH, "../x"))                  # el ID va en un nombre de archivo
    batch, avatars._queue = avatars._queue, {}
    asyncio.run(avatars._fetch(batch))
    assert twitch.asked == [["11", "12"]]                           # una sola llamada para los dos
    assert avatars.pixmap(Platform.TWITCH, "11") is not None
    assert avatars.pixmap(Platform.KICK, "7") is not None
    assert avatars.pixmap(Platform.KICK, "8") is None
    assert len(downloads) == 3 and (tmp_path / "twitch_11.png").is_file()

    again = ChatAvatars({Platform.TWITCH: twitch}, lambda: True, tmp_path)  # otra sesión: sale del disco
    again.request(msg(Platform.TWITCH, "11"))
    assert again.pixmap(Platform.TWITCH, "11") is not None and not again._queue


def test_apagadas_no_piden_nada_y_las_viejas_se_borran(qt_app, tmp_path):
    off = ChatAvatars({}, lambda: False, tmp_path)
    off.request(msg(Platform.TWITCH, "11"))
    assert not off._queue and off.pixmap(Platform.TWITCH, "11") is None

    old = tmp_path / "twitch_5.png"
    old.write_bytes(png_bytes())
    stamp = time.time() - chat_avatars.MAX_AGE_S - 10
    os.utime(old, (stamp, stamp))
    ChatAvatars({}, lambda: True, tmp_path)._purge()
    assert not old.exists()
