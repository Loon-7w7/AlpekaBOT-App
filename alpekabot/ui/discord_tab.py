"""Página «Discord»: una lista corta de avisos; cada uno abre su propia configuración (webhook, interruptor,
textos y vista previa). El autor y el pie de los embeds no se editan."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import QFrame, QLabel, QLineEdit, QStackedWidget, QWidget

from ..core.models import Platform
from ..core.util import spawn
from ..features.discord import AUTHOR_NAME, COLORS, KICK_BANNER, KINDS, AlertKind, fill, message_text, sample_values
from ..i18n import _
from . import theme as t
from .commands_tab import scroll_page
from .widgets import Pill, Toggle, button, frame, hbox, icon_label, label, vbox


IMAGE_H = 150


class _Preview(QFrame):
    """Cómo se ve el embed en Discord (barra del color de la red, autor, título, texto y pie)."""

    def __init__(self, platform: Platform) -> None:
        super().__init__()
        self.setObjectName("discordPreview")
        self.setStyleSheet(f"#discordPreview {{ background: {t.BG_950}; border: 1px solid {t.BORDER}; "
                           f"border-left: 4px solid #{COLORS[platform]:06x}; border-radius: 6px; }}")
        self._title = label("", size=13, bold=True, wrap=True)
        self._text = label("", color=t.TEXT_2, size=12, wrap=True)
        for lbl in (self._title, self._text):
            lbl.setTextFormat(Qt.PlainText)
        self._platform = platform
        self._mention = label("@everyone", color="#c9cdfb", size=12, bold=True)  # así se ve la mención en Discord
        self._image = QLabel()
        self._image.setAlignment(Qt.AlignCenter)
        self._image.setFixedHeight(IMAGE_H)
        self._banner: QPixmap | None = None
        self._net: QNetworkAccessManager | None = None
        self.setLayout(vbox(self._mention, label(AUTHOR_NAME, color=t.TEXT_2, size=11, bold=True), self._title,
                            self._text, self._image,
                            label(datetime.now().strftime("%d/%m/%Y %H:%M"), color=t.TEXT_3, size=10),
                            spacing=4, margins=(14, 10, 14, 10)))
        self.show_options(False, False)

    def show_texts(self, title: str, text: str) -> None:
        self._title.setText(title)
        self._text.setText(text)

    def show_options(self, everyone: bool, image: bool) -> None:
        """@everyone arriba e imagen grande abajo, como en el aviso real."""
        self._mention.setVisible(everyone)
        self._image.setVisible(image)
        if not image:
            return
        if self._platform is Platform.KICK:  # banner fijo de Kick (se descarga una vez)
            self._image.setText(_("Loading image…"))
            self._load_banner()
        else:  # la de Twitch es el directo en vivo: solo se sabe cómo será al avisar
            self._image.setPixmap(QPixmap())
            self._image.setText(_("Live image of your stream"))
            self._image.setStyleSheet(f"background: {t.BG_700}; color: {t.TEXT_3}; border-radius: 4px; font-size: 11px;")

    def _load_banner(self) -> None:
        if self._banner is not None:
            self._set_banner(self._banner)
            return
        if self._net is None:
            self._net = QNetworkAccessManager(self)
        reply = self._net.get(QNetworkRequest(QUrl(KICK_BANNER)))
        reply.finished.connect(lambda: self._banner_loaded(reply))

    def _banner_loaded(self, reply) -> None:
        pix = QPixmap()
        if reply.error() == reply.NetworkError.NoError and pix.loadFromData(reply.readAll()):
            self._banner = pix
            self._set_banner(pix)
        else:
            self._image.setText(_("Kick banner (could not load the preview)"))
        reply.deleteLater()

    def _set_banner(self, pix: QPixmap) -> None:
        self._image.setStyleSheet("")
        self._image.setPixmap(pix.scaledToHeight(IMAGE_H, Qt.SmoothTransformation))


class AlertEditor(QWidget):
    """Configuración de un aviso."""

    def __init__(self, discord, kind: AlertKind, on_back) -> None:
        super().__init__()
        self._discord, self._kind = discord, kind
        settings = discord.settings(kind.key)
        key = kind.key

        self._toggle = Toggle(settings["enabled"])
        self._toggle.toggled.connect(lambda on: discord.update(key, enabled=on))
        self._everyone = Toggle(settings["everyone"])
        self._image = Toggle(settings["image"])
        self._image.toggled.connect(lambda on: discord.update(key, image=on))
        self._everyone.toggled.connect(lambda on: discord.update(key, everyone=on))
        self._url = QLineEdit(discord.url(key))
        self._url.setEchoMode(QLineEdit.Password)  # la URL es un secreto
        self._url.setPlaceholderText("https://discord.com/api/webhooks/…")
        self._msg = label("", size=12, wrap=True)
        self._msg.setTextFormat(Qt.PlainText)
        self._title = self._field("title", kind.title, settings)
        self._text = self._field("text", kind.text, settings)
        self._previews = {p: _Preview(p) for p in kind.platforms}

        previews = []
        for p, preview in self._previews.items():
            if len(self._previews) > 1:
                previews.append(label(p.label, color=t.TEXT_3, size=11))
            previews.append(preview)
        self._toggles = (self._everyone, self._image) if kind.live_options else ()
        for toggle in self._toggles:
            toggle.toggled.connect(lambda _on: self._refresh_preview())
        self._refresh_preview()

        head = hbox(button(_("Back"), slot=on_back), label(kind.name, size=16, bold=True), None,
                    label(_("On"), color=t.TEXT_3, size=11), self._toggle, spacing=10)
        everyone = [hbox(label(_("Show the live image of the stream"), color=t.TEXT_2, size=12), None, self._image),
                    hbox(label(_("Mention @everyone so everybody finds out"), color=t.TEXT_2, size=12), None,
                         self._everyone),
                    label(_("Everyone in the Discord server will get a notification each time you go live."),
                          color=t.TEXT_3, size=11, wrap=True)] if kind.live_options else []
        card = frame("cardHi", vbox(
            label(kind.description, color=t.TEXT_3, size=12, wrap=True),
            label(_("Webhook link (the Discord channel where it is sent)"), color=t.TEXT_2, size=12),
            hbox(self._url, button(_("Save"), "check", "primary", self._save),
                 button(_("Send test"), "send", slot=self._test), spacing=10),
            self._msg,
            *everyone,
            label(_("Title"), color=t.TEXT_2, size=12), self._title,
            label(_("Text"), color=t.TEXT_2, size=12), self._text,
            label(_("You can use $channel, $platform, $title, $game and $url. Leave a box empty to use the default text. The link is always added at the end of the text. The author and the footer (date and time) are always the same."),
                  color=t.TEXT_3, size=11, wrap=True),
            spacing=8, margins=(22, 18, 22, 20)))
        preview_card = frame("cardHi", vbox(label(_("PREVIEW"), "sectionTitle"), *previews,
                                            spacing=8, margins=(22, 18, 22, 20)))
        self.setLayout(vbox(scroll_page(vbox(head, card, preview_card, None, spacing=16, margins=(28, 22, 28, 24))),
                            spacing=0))

    def _field(self, name: str, default: str, settings: dict) -> QLineEdit:
        edit = QLineEdit(settings[name])
        edit.setPlaceholderText(default)  # vacío = el texto de serie
        edit.setMaxLength(256 if name == "title" else 500)
        edit.textChanged.connect(lambda _text: self._refresh_preview())
        edit.editingFinished.connect(lambda: self._discord.update(self._kind.key, **{name: edit.text().strip()}))
        return edit

    def _refresh_preview(self) -> None:
        for p, preview in self._previews.items():
            values = sample_values(p)
            preview.show_texts(fill(self._title.text() or self._kind.title, values),
                               message_text(self._kind, {"text": self._text.text()}, values))
            preview.show_options(*(tg.isChecked() for tg in self._toggles) if self._toggles else (False, False))

    def _show(self, text: str, ok: bool) -> None:
        self._msg.setStyleSheet(f"color: {t.GREEN if ok else t.RED}; font-size: 12px;")
        self._msg.setText(text)

    def _save(self) -> bool:
        try:
            self._discord.set_url(self._kind.key, self._url.text())
        except ValueError as exc:
            self._show(str(exc), False)
            return False
        self._show(_("Saved."), True)
        return True

    def _test(self) -> None:
        if self._save() and self._discord.url(self._kind.key):
            spawn(self._send_test())

    async def _send_test(self) -> None:
        error = await self._discord.send_test(self._kind.key)
        self._show(error or _("Test sent. Look in your Discord channel."), error is None)


class AlertRow(QFrame):
    """Una línea de la lista: nombre, estado y botón para configurarla."""

    def __init__(self, discord, kind: AlertKind, on_open) -> None:
        super().__init__()
        self.setObjectName("cardHi")
        self._discord, self._key = discord, kind.key
        self._pill = Pill("", t.TEXT_3, size=10)
        self.setLayout(hbox(
            icon_label("send", t.ACCENT_SOFT, 18),
            vbox(label(kind.name, size=14, bold=True), label(kind.description, color=t.TEXT_3, size=12, wrap=True),
                 spacing=2),
            self._pill, button(_("Configure"), "settings", slot=lambda: on_open(kind.key)),
            spacing=14, margins=(20, 16, 20, 16)))
        self.refresh()

    def refresh(self) -> None:
        if not self._discord.settings(self._key)["enabled"]:
            self._pill.set(_("OFF"), t.TEXT_3)
        elif not self._discord.url(self._key):
            self._pill.set(_("NO LINK"), t.AMBER)
        else:
            self._pill.set(_("ON"), t.GREEN)


class DiscordTab(QWidget):
    title = "Discord"
    icon = "send"

    def __init__(self, bot, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.actions = None
        discord = bot.discord
        self._rows = [AlertRow(discord, kind, self._open) for kind in KINDS.values()]
        intro = label(_("Choose an announcement to set up its Discord channel, its texts and see how it looks."),
                      color=t.TEXT_3, size=12, wrap=True)
        help_ = label(_("In Discord: channel settings → Integrations → Webhooks → New webhook → Copy webhook link."),
                      color=t.TEXT_3, size=11, wrap=True)
        listing = QWidget()
        listing.setLayout(vbox(scroll_page(vbox(intro, *self._rows, help_, None, spacing=14,
                                                margins=(28, 22, 28, 24))), spacing=0))
        self._stack = QStackedWidget()
        self._stack.addWidget(listing)
        self._editors = {k: AlertEditor(discord, kind, self._back) for k, kind in KINDS.items()}
        for editor in self._editors.values():
            self._stack.addWidget(editor)
        self.setLayout(vbox(self._stack, spacing=0))

    def _open(self, key: str) -> None:
        self._stack.setCurrentWidget(self._editors[key])

    def _back(self) -> None:
        for row in self._rows:
            row.refresh()
        self._stack.setCurrentIndex(0)
