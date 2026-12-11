"""Ventana principal de AlpekaBOT (diseño «stitch_minimalist_desktop_ui_design»).

Ventana sin marco: barra lateral a la izquierda; a la derecha, la cabecera (migas
de pan, acciones de la página y botones de la ventana), las
páginas y la barra «Sonando ahora».
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from typing import Callable

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QFrame,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QWidget,
)

from ..core.util import spawn
from ..i18n import _
from .. import APP_NAME, __version__
from ..bot import AlpekaBot
from ..core.models import AccountRole, ChatMessage, ConnectionState, Platform, StreamInfo
from ..features.moderation import Chatter, ModAction, format_duration
from ..features.songs import SongQueued, SongStatus
from ..features.updater import UpdateError, UpdateInfo
from ..features.youtube import format_clock as song_duration
from ..integrations.vtube_studio import VTSState, VTSStatus
from ..paths import IS_FROZEN
from ..platforms.base import PlatformError
from . import theme as t
from .chat_avatars import ChatAvatars
from .chat_view import ChatView
from .commands_tab import CommandsTab
from .connections_dialog import ConnectionsDialog
from .frameless import CORNER_RADIUS, FramelessHelper, WindowButtons, WindowOutline, corner_styles, is_caption_area
from .log_panel import LogPanel, QtLogHandler
from .moderation_tab import ModerationTab
from .overlay_dialog import OverlayDialog
from .settings_dialog import SettingsDialog
from .assistant_tab import AssistantTab
from .discord_tab import DiscordTab
from .stream_tab import StreamTab
from .shell import COMPACT_BELOW, HEADER_H, NowPlayingBar, Sidebar
from .songs_tab import SongsTab
from .timers_tab import TimersTab
from .tts_player import QtTtsPlayer
from .tts_tab import TtsTab
from .voice_capture import VoiceAssistant
from .voice_detector import VoiceDetector
from .update_dialog import UpdateDialog
from .vtube_tab import VTubeTab
from .widgets import SearchBox, button, frame, hbox, icon_button, label, vbox
from .youtube_player import WebPlayer

log = logging.getLogger(__name__)

SHUTDOWN_TIMEOUT_S = 10
PROGRESS_POLL_MS = 1000
UPDATE_CHECK_DELAY_S = 5  # deja terminar el arranque antes de consultar GitHub
FIRST_RUN_SETTINGS_DELAY_MS = 2500  # primera vez: Configuración se abre cuando la ventana ya está lista
FOOTER_TEXT = "Producciones Alpeka/LonyArts"
FOOTER_H = 22
MIN_WIDTH, MIN_HEIGHT = 800, 560  # tamaño mínimo de la ventana (la interfaz se adapta hasta ahí)


class ElidedTitle(QLabel):
    """Título de la cabecera: se recorta con «…» según el ancho que le deje la cabecera."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("crumbPage")
        self.setStyleSheet("font-size: 14px;")
        self.setMinimumWidth(40)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._full = ""

    def set_full(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._elide()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        self.setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(20, self.width())))


class MainWindow(QMainWindow):
    def __init__(self, bot: AlpekaBot, log_handler: QtLogHandler,
                 progress: Callable[[str, float], None] | None = None) -> None:
        """``progress(texto, 0..1)`` avisa a la pantalla de carga de en qué paso va."""
        super().__init__()
        step = progress or (lambda _text, _value: None)
        self.bot = bot
        self._closing = False
        self._ready_to_close = False
        self._settings: SettingsDialog | None = None
        self._update_dialog: UpdateDialog | None = None
        self._pending_update: tuple[UpdateInfo, object] | None = None
        self._pending_restart = False
        self._tray_hint_shown = False
        self._quit_requested = False  # salir de verdad aunque «cerrar a la bandeja» esté activo
        self._tray = self._build_tray()
        self._fit_margins = (0, 0, 0, 0)

        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1440, 900)
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self._frameless = FramelessHelper(self, self._is_caption)

        # ------------------------------------------------------------ páginas
        self.chat = ChatView()
        self.avatars = ChatAvatars(bot.platforms, lambda: bot.config.ui.chat_avatars, bot.chat_avatar_dir(), self)
        bot.bus.chat_avatars_changed.connect(self.avatars.updated)  # al activarlas o apagarlas se repinta
        self.chat.set_avatars(self.avatars)
        self.chat.set_bot_check(self._is_bot_message)
        self.chat.send_requested.connect(self._on_send)
        self.chat.moderation_requested.connect(self._on_moderation_requested)
        self.player = WebPlayer(self)
        bot.songs.attach_player(self.player)
        step(_("Loading commands…"), 0.62)
        self.commands_page = CommandsTab(
            bot.commands, bot.bus, lambda: bot.builtin_commands,
            builtin_info=lambda: {bot.tts.config.command: ("mensaje", _("Reads the message out loud (text to voice)."), "TTS")},
            builtin_enabled=bot.builtin_enabled, set_builtin_enabled=bot.set_builtin_enabled,
            builtin_aliases=bot.builtin_aliases, set_builtin_aliases=bot.set_builtin_aliases,
        )
        self.stream_page = StreamTab(bot)
        self.timers_page = TimersTab(bot.timers, bot.bus)
        step(_("Loading songs…"), 0.72)
        self.songs_page = SongsTab(bot.songs, bot.bus, self.player, self._owner_name, self._default_platform,
                                   open_overlay=self.open_overlay_editor)
        self.tts_player = QtTtsPlayer(self)
        bot.tts.attach_player(self.tts_player)
        step(_("Loading text to voice and moderation…"), 0.82)
        self.voice_detector = VoiceDetector(bot.tts, self)
        self.voice_detector.sync()  # si la función quedó activa, abre el micrófono ya
        self.tts_page = TtsTab(bot.tts, bot.bus, bot, detector=self.voice_detector)
        self.moderation_page = ModerationTab(bot.moderation, bot.bus)
        self.vtube_page = VTubeTab(bot)
        self.discord_page = DiscordTab(bot)
        self.voice_assistant = VoiceAssistant(bot.assistant, bot.bus, lambda: bot.tts.current is not None,
                                          lambda: bot.config.tts.output_device, self)
        self.assistant_page = AssistantTab(bot.assistant, self.voice_assistant, bot.bus)
        self.console_page = LogPanel(log_handler)

        # acciones de la cabecera del chat
        self._chat_filter = SearchBox(_("Search messages or users…"))
        self._chat_filter.setMinimumWidth(130)
        self._chat_filter.setMaximumWidth(300)
        self._chat_filter.textChanged.connect(self.chat.set_filter)
        clear_chat = icon_button("trash-2", _("Clear the app chat"), self.chat.clear, t.TEXT_2, 16, "iconBox")
        chat_actions = QWidget()
        chat_actions.setLayout(hbox(self._chat_filter, clear_chat, spacing=10))

        step(_("Building the window…"), 0.92)
        self._pages: dict[str, tuple[QWidget, str, str, QWidget | None]] = {
            "chat": (self.chat, _("Live chat (Twitch + Kick)"), "message-square", chat_actions),
            "stream": (self.stream_page, StreamTab.title, StreamTab.icon, None),
            "commands": (self.commands_page, CommandsTab.title, CommandsTab.icon, self.commands_page.actions),
            "timers": (self.timers_page, TimersTab.title, TimersTab.icon, self.timers_page.actions),
            "songs": (self.songs_page, SongsTab.title, SongsTab.icon, self.songs_page.actions),
            "tts": (self.tts_page, TtsTab.title, TtsTab.icon, self.tts_page.actions),
            "moderation": (self.moderation_page, ModerationTab.title, ModerationTab.icon, None),
            "vtube": (self.vtube_page, VTubeTab.title, VTubeTab.icon, self.vtube_page.actions),
            "discord": (self.discord_page, DiscordTab.title, DiscordTab.icon, None),
            "assistant": (self.assistant_page, AssistantTab.title, AssistantTab.icon, None),
            "console": (self.console_page, LogPanel.title, LogPanel.icon, self.console_page.actions),
        }
        self._stack = QStackedWidget()
        self._stack.setObjectName("pages")
        for page, *_rest in self._pages.values():
            self._stack.addWidget(page)

        # ----------------------------------------------------------- cabecera
        self._crumb_icon = QLabel()
        self._crumb_page = ElidedTitle()
        self._crumb_root = label("AlpekaBot", "crumbRoot", size=14)
        self._crumb_sep = label("/", color=t.TEXT_4, size=14)
        crumb = hbox(self._crumb_root, self._crumb_sep, self._crumb_icon, self._crumb_page, spacing=10)
        self._actions_slot = hbox(spacing=0)
        crumb.setStretchFactor(self._crumb_page, 1)  # el título se recorta con «…» si las acciones no caben
        self._win_buttons = WindowButtons(self)
        sep = QFrame()
        sep.setFixedSize(1, 26)
        sep.setStyleSheet(f"background: {t.BORDER};")
        header_lay = hbox(crumb, self._actions_slot, 12, sep, 6, self._win_buttons,
                          spacing=10, margins=(24, 0, 10, 0))
        header_lay.setStretchFactor(crumb, 1)
        self._header = frame("header", header_lay)
        self._header.setFixedHeight(HEADER_H)

        # ------------------------------------------------- lateral e inferior
        self.sidebar = Sidebar()
        self.sidebar.page_requested.connect(self.show_page)
        self.sidebar.settings_requested.connect(self.open_settings)
        self.sidebar.power_requested.connect(self.open_connections)
        self.sidebar.profile_requested.connect(self._choose_profile)
        self.now_bar = NowPlayingBar()
        self.now_bar.play_pause.connect(self._toggle_play)
        self.now_bar.previous.connect(lambda: bot.songs.previous())
        self.now_bar.skip.connect(lambda: bot.songs.skip())
        self.now_bar.stop.connect(lambda: bot.songs.stop())
        self.now_bar.volume_changed.connect(bot.songs.set_volume)
        self.now_bar.console_requested.connect(lambda: self.show_page("console"))

        right = QWidget()
        right.setObjectName("contentArea")  # transparente: las esquinas las pintan cabecera y barra inferior
        right.setLayout(vbox(self._header, self._stack, self.now_bar, spacing=0))
        self._footer = QLabel(FOOTER_TEXT)
        self._footer.setObjectName("appFooter")
        self._footer.setAlignment(Qt.AlignCenter)
        self._footer.setFixedHeight(FOOTER_H)
        root = QWidget()
        root.setObjectName("roundedRoot")
        root.setLayout(vbox(hbox(self.sidebar, right, spacing=0), self._footer, spacing=0))
        self.setCentralWidget(root)
        # Esquinas redondeadas propias: ventana transparente y cada pieza del borde con su radio
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet("QMainWindow { background: transparent; } QWidget#roundedRoot, QWidget#contentArea"
                           " { background: transparent; }")
        self._outline = WindowOutline(root)
        self._apply_corners()

        # ------------------------------------------------------------ eventos
        bus = bot.bus
        bus.chat_message.connect(self._on_chat_message)
        bus.connection_state.connect(self._on_connection_state)
        bus.stream_status.connect(self._on_stream_status)
        bus.mod_action.connect(self._on_mod_action)
        bus.song_queued.connect(self._on_song_queued)
        bus.assistant_event.connect(lambda text, kind: self.chat.add_system(_("Assistant: ") + text, kind))
        bus.song_status.connect(self._on_song_status)
        bus.songs_changed.connect(self._update_counters)
        bus.commands_changed.connect(self._update_counters)
        bus.timers_changed.connect(self._update_counters)
        bus.tts_changed.connect(self._update_counters)
        bus.account_changed.connect(lambda *_args: self._refresh_accounts())
        bus.vts_status.connect(self._on_vts_status)
        self.chat.count_changed.connect(lambda n: self.sidebar.items["chat"].set_badge(str(n), t.TEXT_2))

        self._progress = QTimer(self)
        self._progress.setInterval(PROGRESS_POLL_MS)
        self._progress.timeout.connect(self._poll_progress)
        self._progress.start()

        self._refresh_accounts()
        self._update_counters()
        self._on_song_status(bot.songs.status)
        self.show_page("chat")
        self._update_actions()

    # ------------------------------------------------------- ventana sin marco
    def _is_caption(self, pos: QPoint) -> bool:
        return is_caption_area(self._header, self, pos) or is_caption_area(self.sidebar.logo, self, pos)

    def nativeEvent(self, event_type, message):  # noqa: N802 (Qt)
        result = self._frameless.native_event(event_type, message)
        return result if result is not None else super().nativeEvent(event_type, message)

    def setVisible(self, visible: bool) -> None:  # noqa: N802 (Qt)
        if visible and not self.isVisible():
            self._frameless.before_first_show()
        super().setVisible(visible)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().showEvent(event)
        self._frameless.after_show()

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt)
        if event.button() == Qt.LeftButton and self._frameless.mouse_press(event.position().toPoint()):
            return
        super().mousePressEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self._win_buttons.update_state()
            self._apply_corners()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        self._fit_to_screen()
        self._adapt_to_width()

    def _adapt_to_width(self) -> None:
        """Ventana estrecha: barra lateral de solo iconos y cabecera sin la ruta «AlpekaBot /»."""
        narrow = self.width() < COMPACT_BELOW
        if narrow == self.sidebar.compact:
            return
        # un solo repintado al cambiar de modo: sin esto se ven los pasos intermedios (parpadeo)
        self.setUpdatesEnabled(False)
        try:
            self._apply_compact(narrow)
        finally:
            self.setUpdatesEnabled(True)

    def _apply_compact(self, narrow: bool) -> None:
        self.sidebar.set_compact(narrow)
        self._crumb_root.setVisible(not narrow)
        self._crumb_sep.setVisible(not narrow)
        for page, *_rest in self._pages.values():
            adapt = getattr(page, "set_compact", None)
            if adapt is not None:
                adapt(narrow)

    def _fit_to_screen(self) -> None:
        """Maximizada, Windows saca la ventana ~8 px por cada lado de la pantalla: la interfaz
        se queda con márgenes interiores para que todo se vea dentro del área de trabajo."""
        margins = (0, 0, 0, 0)
        screen = self.screen()
        if self.isMaximized() and screen is not None:
            avail, geo = screen.availableGeometry(), self.geometry()
            margins = (max(0, avail.left() - geo.left()), max(0, avail.top() - geo.top()),
                       max(0, geo.right() - avail.right()), max(0, geo.bottom() - avail.bottom()))
        if margins != self._fit_margins:
            self._fit_margins = margins
            self.setContentsMargins(*margins)

    def _apply_corners(self) -> None:
        """Maximizada, la ventana toca los bordes de la pantalla: sin esquinas redondeadas."""
        self._fit_to_screen()
        radius = 0 if (self.isMaximized() or self.isFullScreen()) else CORNER_RADIUS
        styles = corner_styles(radius)
        self.sidebar.setStyleSheet(styles["sidebar"])
        self._header.setStyleSheet(styles["header"])
        self.now_bar.setStyleSheet(styles["nowBar"])
        self._footer.setStyleSheet(styles["footer"])
        self._outline.radius = radius
        self._outline.update()

    # ------------------------------------------------------------- navegación
    def show_page(self, key: str) -> None:
        page, title, icon, actions = self._pages[key]
        self._stack.setCurrentWidget(page)
        self._crumb_icon.setPixmap(t.pixmap(icon, t.ACCENT_SOFT, 17))
        self._crumb_page.set_full(title)
        while self._actions_slot.count():
            item = self._actions_slot.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().setParent(None)
        if actions is not None:
            self._actions_slot.addWidget(actions)
            actions.show()
        self.sidebar.select(key)

    # --------------------------------------------------------------- arranque
    def on_startup(self) -> None:
        self.bot.start()
        self.voice_assistant.sync()  # si quedó activo, vuelve a escuchar
        spawn(self._start_player())
        spawn(self.bot.start_overlay())
        if IS_FROZEN:  # desde el código fuente se actualiza con git
            spawn(self._auto_check_updates())
        cfg = self.bot.config.twitch
        if not any(c.is_configured for c in self.bot.platforms.values()):
            self.chat.add_system(_("Welcome to AlpekaBOT. Set up Twitch or Kick in “Settings” to start."))
            # Se espera a que la ventana termine de abrirse (reproductor incluido):
            # si no, Windows la trae al frente después y la Configuración queda detrás.
            QTimer.singleShot(FIRST_RUN_SETTINGS_DELAY_MS, self._open_first_run_settings)
        elif cfg.auto_connect:
            spawn(self._connect())
        else:
            self.chat.add_system(_("Press the power button (bottom left) to connect to the chat."))

    def _open_first_run_settings(self) -> None:
        if self._closing:
            return
        self.raise_()
        self.activateWindow()
        self.open_settings()

    def open_overlay_editor(self) -> None:
        dlg = OverlayDialog(self.bot, self)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.open()

    async def _start_player(self) -> None:
        try:
            await self.player.start()
        except Exception:
            log.exception("No se pudo iniciar el reproductor de YouTube")

    # --------------------------------------------------------- actualizaciones
    async def _auto_check_updates(self) -> None:
        """Consulta silenciosa al abrir: un fallo aquí no debe molestar al usuario."""
        await asyncio.sleep(UPDATE_CHECK_DELAY_S)
        updater = self.bot.updater
        try:
            updater.cleanup()
            info = await updater.check()
        except UpdateError as exc:
            log.info("Actualizaciones: %s", exc)
            return
        except Exception:
            log.exception("Error comprobando actualizaciones")
            return
        if info is not None:
            self.show_update(info)

    def show_update(self, info: UpdateInfo) -> None:
        if self._closing or self._update_dialog is not None:
            return
        if self._settings is not None:  # no apilar ventanas modales
            self.chat.add_system(_("AlpekaBOT {0} is available: Settings → Updates.").format(info.version))
            return
        dialog = UpdateDialog(self.bot.updater, info, self.bot.any_connected, self)
        dialog.install_requested.connect(self._install_update)
        dialog.finished.connect(lambda _result: setattr(self, "_update_dialog", None))
        self._update_dialog = dialog
        dialog.open()

    def _restart(self) -> None:
        """Cierre ordenado y, al final (ver ``_shutdown``), se vuelve a abrir la app."""
        self._pending_restart = True
        self.quit_app()

    def _install_update(self, info: UpdateInfo, path) -> None:
        """El instalador se lanza al final del cierre ordenado (ver ``_shutdown``)."""
        self._pending_update = (info, path)
        self.quit_app()

    # ------------------------------------------------------------- acciones
    def open_settings(self) -> None:
        if self._settings is None:
            self._settings = SettingsDialog(self.bot, self)
            self._settings.finished.connect(lambda _result: setattr(self, "_settings", None))
            self._settings.update_found.connect(self.show_update)
            self._settings.restart_requested.connect(self._restart)
            self._settings.tray_changed.connect(self._tray.setVisible)
            self._settings.open()
        self._settings.raise_()
        self._settings.activateWindow()

    def open_connections(self) -> None:
        """Botón de apagado: modal para conectar o desconectar cada plataforma."""
        if self._closing:
            return
        dlg = ConnectionsDialog(self.bot, self)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.open()

    async def _connect(self) -> None:
        """Conexión automática al abrir la app."""
        for err in await self.bot.connect_all():
            self.chat.add_system(err, "error")
        self._update_actions()

    def _on_send(self, platform: Platform | None, text: str) -> None:
        spawn(self._send(platform, text))

    async def _send(self, platform: Platform | None, text: str) -> None:
        targets = [platform] if platform else [p for p, c in self.bot.platforms.items() if c.is_connected]
        ok = False
        for p in targets:
            try:
                await self.bot.send_message(p, text)
                ok = True
            except PlatformError as exc:
                self.chat.add_system(f"{p.label}: {exc}", "error")
            except Exception:
                log.exception("Error enviando mensaje a %s", p.label)
                self.chat.add_system(_("{0}: error sending the message").format(p.label), "error")
        if ok:
            self.chat.clear_input()

    def _toggle_play(self) -> None:
        st = self.bot.songs.status
        if st.current is not None and not st.paused:
            self.bot.songs.pause()
        else:
            self.bot.songs.play()

    # ------------------------------------------------------------ moderación
    def _on_moderation_requested(self, action: str, msg: ChatMessage) -> None:
        """Clic derecho sobre un mensaje del chat."""
        seconds, reason = 0, ""
        if action == "timeout:custom":
            # Diálogos estáticos breves: se toleran (ver CLAUDE.md, «Ventanas en la UI»)
            minutes, ok = QInputDialog.getInt(
                self, _("Mute"), _("Minutes to mute {0}:").format(msg.user_name), 10, 1, 20_160
            )
            if not ok:
                return
            action, seconds = "timeout", minutes * 60
        elif action.startswith("timeout:"):
            action, seconds = "timeout", int(action.split(":", 1)[1])
        if action in ("timeout", "ban"):
            blocking = action == "ban"
            prompt = (_("Reason (optional) for blocking {0}:") if blocking else _("Reason (optional) for muting {0}:")).format(msg.user_name)
            reason, ok = QInputDialog.getText(self, _("Block") if action == "ban" else _("Mute"), prompt)
            if not ok:
                return
        spawn(self._moderate(action, msg, seconds, reason.strip()))

    async def _moderate(self, action: str, msg: ChatMessage, seconds: int, reason: str) -> None:
        mod = self.bot.moderation
        target = Chatter(msg.user_id, msg.user_name, msg.badges)
        try:
            if action == "delete":
                await mod.delete(msg)
            elif action == "timeout":
                await mod.timeout(msg.platform, target, seconds, reason)
            elif action == "ban":
                await mod.ban(msg.platform, target, reason)
            elif action == "unban":
                await mod.unban(msg.platform, target)
            elif action == "permit":
                secs = mod.permit(msg.platform, msg.user_login, msg.user_name)
                await self.bot.send_message(
                    msg.platform, _("@{0} you can send a link for {1}.").format(msg.user_name, format_duration(secs))
                )
        except PlatformError as exc:
            self.chat.add_system(f"{msg.platform.label}: {exc}", "error")
        except Exception:
            log.exception("Error de moderación")
            self.chat.add_system(_("Unexpected error while moderating (see the console)"), "error")

    def _on_mod_action(self, a: ModAction) -> None:
        by = f"{a.moderator}, auto" if a.source == "auto" else a.moderator
        reason = f" — {a.reason}" if a.reason else ""
        self.chat.add_mod_action(a.platform, f"{a.user_name}: {a.label}{reason} ({by})")

    # ---------------------------------------------------------------- eventos
    def _is_bot_message(self, msg: ChatMessage) -> bool:
        client = self.bot.platforms.get(msg.platform)
        return client is not None and client.bot_user_id is not None and msg.user_id == client.bot_user_id

    def _on_chat_message(self, msg: ChatMessage) -> None:
        self.chat.add_message(msg)

    def _on_song_queued(self, ev: SongQueued) -> None:
        client = self.bot.platforms.get(ev.platform)
        bot_name = getattr(getattr(client, "bot", None), "display_name", "") or "AlpekaBot"
        self.chat.add_song_card(ev.platform, bot_name, ev.song.title, song_duration(ev.song.duration_s),
                                ev.position, ev.playing, ev.reply)

    def _on_song_status(self, st: SongStatus) -> None:
        self.now_bar.set_status(st)
        if st.current is None:
            self.songs_page.set_progress(0, 0)

    def _poll_progress(self) -> None:
        # También en pausa: se puede adelantar sin reanudar y la barra inferior debe enterarse
        if self.bot.songs.status.current is not None:
            self.player.query_progress(self._on_progress)

    def _on_progress(self, pos: float, dur: float) -> None:
        if self.bot.songs.status.current is None:
            return
        self.now_bar.set_progress(pos, dur)
        self.songs_page.set_progress(pos, dur)
        self.bot.overlay.set_progress(pos, dur)

    def _on_connection_state(self, platform: Platform, state: ConnectionState, detail: str) -> None:
        self.sidebar.cards[platform].set_state(state, detail)
        if state is ConnectionState.CONNECTED:
            self.chat.add_system(f"{platform.label}: conectado ({detail})", "ok")
            self._refresh_accounts()
            spawn(self._update_avatar(platform))
        elif state is ConnectionState.DISCONNECTED:
            self.chat.add_system(f"{platform.label}: desconectado")
        elif state is ConnectionState.ERROR:
            self.chat.add_system(_("{0}: error while connecting ({1})").format(platform.label, detail), "error")
        self._update_actions()

    def _on_stream_status(self, info: StreamInfo) -> None:
        card = self.sidebar.cards.get(info.platform)
        if card is not None:
            card.set_live(info.is_live)
            card.setToolTip(f"{info.title}\n{info.game}" if info.is_live else "")

    def _on_vts_status(self, st: VTSStatus) -> None:
        color = {VTSState.CONNECTED: t.GREEN, VTSState.OFF: None}.get(st.state, t.AMBER)
        self.sidebar.items["vtube"].set_dot(color)

    # ---------------------------------------------------------------- estado
    def _owner_name(self) -> str:
        platform = self._owner_platform()
        acc = self._account(platform, AccountRole.STREAMER) if platform else None
        return acc.display_name if acc else "Streamer"

    def _default_platform(self) -> Platform:
        connected = [p for p, c in self.bot.platforms.items() if c.is_connected]
        return connected[0] if connected else Platform.TWITCH

    def _account(self, platform: Platform, role: AccountRole):
        try:
            return self.bot.account(platform, role)
        except Exception:  # keyring no disponible
            return None

    def _refresh_accounts(self) -> None:
        for p, card in self.sidebar.cards.items():
            acc = self._account(p, AccountRole.STREAMER)
            card.set_channel(acc.login if acc else _("no account"))
        self.sidebar.set_user(self._owner_name())
        self._show_cached_avatar()

    def _owner_platform(self) -> Platform | None:
        """La plataforma cuyo streamer da el nombre y la foto de la barra lateral: la elegida por el usuario
        y, si no hay o ya no tiene cuenta, la primera con cuenta."""
        chosen = self.bot.config.ui.profile_platform
        accounts = [p for p in Platform if self._account(p, AccountRole.STREAMER)]
        return next((p for p in accounts if p.value == chosen), accounts[0] if accounts else None)

    def _choose_profile(self, pos) -> None:
        """Clic en la tarjeta de usuario: menú para elegir de qué cuenta salen el nombre y la foto."""
        menu = QMenu(self)
        current = self._owner_platform()
        for p in Platform:
            acc = self._account(p, AccountRole.STREAMER)
            if acc is None:
                continue
            action = menu.addAction(f"{p.label} · {acc.display_name}")
            action.setCheckable(True)
            action.setChecked(p is current)
            action.triggered.connect(lambda _checked=False, plat=p: self._set_profile(plat))
        if menu.isEmpty():
            menu.addAction(_("No streamer account is connected yet")).setEnabled(False)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.popup(pos)  # popup(), no exec(): exec() frena las tareas de qasync

    def _set_profile(self, platform: Platform) -> None:
        self.bot.set_profile_platform(platform)
        self._refresh_accounts()
        if self.bot.cached_avatar(platform) is None:
            spawn(self._update_avatar(platform))

    def _show_cached_avatar(self) -> None:
        platform = self._owner_platform()
        self.sidebar.set_avatar(self.bot.cached_avatar(platform) if platform else None)

    async def _update_avatar(self, platform: Platform) -> None:
        if platform is self._owner_platform() and await self.bot.fetch_avatar(platform):
            self._show_cached_avatar()

    def _update_counters(self) -> None:
        items = self.sidebar.items
        items["commands"].set_badge(str(self.commands_page.count), t.TEXT_3)
        items["timers"].set_dot(t.GREEN if self.timers_page.any_enabled else None)
        pending = len(self.bot.songs.repo.queue_pending())
        items["songs"].set_badge(str(pending) if pending else "", t.AMBER, True)
        tts_pending = len(self.bot.tts.pending)
        items["tts"].set_badge(str(tts_pending) if tts_pending else "", t.GREEN, True)

    def _update_actions(self) -> None:
        connected = self.bot.any_connected
        self.sidebar.set_presence(connected)
        self.chat.set_platforms([p for p, c in self.bot.platforms.items() if c.is_connected])

    # ------------------------------------------------------------------ cierre
    def _build_tray(self) -> QSystemTrayIcon:
        tray = QSystemTrayIcon(QIcon(str(t.ASSETS / "app.ico")), self)
        tray.setToolTip(APP_NAME)
        menu = QMenu(self)
        menu.addAction(_("Open AlpekaBOT"), self.show_from_tray)
        menu.addAction(_("Quit"), self.quit_app)
        tray.setContextMenu(menu)  # el menú lo guarda la ventana: la bandeja no lo borra
        tray.activated.connect(lambda why: self.show_from_tray() if why == QSystemTrayIcon.Trigger else None)
        tray.setVisible(self.bot.config.ui.close_to_tray and QSystemTrayIcon.isSystemTrayAvailable())
        return tray

    def show_from_tray(self) -> None:
        self.showNormal() if self.isMinimized() else self.show()
        self.raise_()
        self.activateWindow()

    def quit_app(self) -> None:
        """Cierre ordenado de verdad (Salir, Ctrl+C, reinicio, actualización)."""
        self._quit_requested = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt)
        if self._ready_to_close:
            event.accept()
            return
        # Con la sesión de Windows terminando no se puede quedar en la bandeja
        if (self.bot.config.ui.close_to_tray and self._tray.isVisible() and not self._quit_requested
                and not QGuiApplication.instance().isSavingSession()):
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._tray.showMessage(APP_NAME, _("AlpekaBOT keeps running in the tray. Right-click its icon and choose Quit to close it."),
                                       QSystemTrayIcon.Information, 6000)
            return
        event.ignore()
        if not self._closing:
            self._closing = True
            self.setEnabled(False)
            self._progress.stop()
            spawn(self._shutdown())

    async def _shutdown(self) -> None:
        self.voice_assistant.close()
        try:
            await asyncio.wait_for(self.bot.shutdown(), SHUTDOWN_TIMEOUT_S)
            await self.player.close()
        except Exception:
            log.exception("Error al cerrar")
        if self._pending_update is not None:
            try:
                await self.bot.updater.launch(*self._pending_update)
            except UpdateError as exc:  # al volver a abrir la app se ofrecerá de nuevo
                log.error("Actualización: %s", exc)
        elif self._pending_restart:
            # Empaquetada: sys.argv[0] es el .exe; desde el código, main.py (el cwd no cambia)
            args = sys.argv[1:] if IS_FROZEN else sys.argv
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            exe = sys.executable
            windowless = exe[:-len("python.exe")] + "pythonw.exe" if exe.lower().endswith("python.exe") else ""
            if not IS_FROZEN and windowless and os.path.exists(windowless):
                exe = windowless  # python.exe abriría una ventana de terminal al reiniciar desde el código
            try:
                subprocess.Popen([exe, *args], creationflags=flags, close_fds=True)  # noqa: S603
            except OSError as exc:
                log.error("No se pudo reiniciar: %s", exc)
        self._ready_to_close = True
        self.close()


