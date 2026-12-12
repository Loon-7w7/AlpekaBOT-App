"""Ventana de configuración: credenciales de la app de Twitch y cuentas conectadas."""

from __future__ import annotations

import asyncio
import logging
from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSystemTrayIcon,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import i18n
from ..i18n import LANGUAGES, _
from .. import __version__, autostart, credentials
from ..bot import AlpekaBot
from ..core.models import AccountInfo, AccountRole, Platform
from ..features.updater import UpdateError
from ..paths import IS_FROZEN
from ..platforms.kick import auth as kick_auth
from ..platforms.kick.tunnel import normalize_domain
from ..platforms.kick.webhook import WEBHOOK_PATH
from ..platforms.base import PlatformError
from . import theme as t
from .backup_dialog import BackupDialog
from .widgets import ChipGroup, ModalDialog, Toggle, button, copy_text

BETA_IMPACT = (
    _("You will get news before anyone else, but:<br>• <b>It may fail or close</b>: it is a test version with no promises.<br>• <b>It uses your same data</b> (commands, songs, accounts): if the beta changes something, the stable version may not understand it.<br>• <b>You cannot go back from the app</b>: if you turn it off you will stay on the beta until the stable version passes it.<br>• Sometimes there is no beta available: then you only get the stable version.")
)

log = logging.getLogger(__name__)

_TWITCH_HELP = (
    _("Just sign in with your two accounts: when you press <b>Connect</b>, <b>twitch.tv/activate</b> opens with a code. Check that it matches the one here and press <b>Activate</b>.")
)


class _AccountRow(QWidget):
    """Fila con el estado de una cuenta y los botones conectar/olvidar."""

    def __init__(self, dialog: "SettingsDialog", platform: Platform, role: AccountRole, hint: str) -> None:
        super().__init__()
        self._dialog = dialog
        self._platform = platform
        self._role = role
        self._task: asyncio.Task | None = None

        self._status = QLabel()
        self._status.setToolTip(hint)
        self._status.setWordWrap(True)
        self._status.setOpenExternalLinks(True)
        self._code_url = ""
        # Twitch: copiar el enlace de activación (p. ej. para abrirlo en una ventana de incógnito)
        self._copy_link = QPushButton(_("Copy link"))
        self._copy_link.clicked.connect(lambda: copy_text(self._code_url))
        self._copy_link.hide()
        self._connect = QPushButton()
        self._connect.clicked.connect(self._on_connect_clicked)
        self._forget = QPushButton(_("Forget"))
        self._forget.clicked.connect(self._on_forget)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._status, 1)
        lay.addWidget(self._copy_link)
        lay.addWidget(self._connect)
        lay.addWidget(self._forget)
        self.refresh()

    def refresh(self) -> None:
        info = self._dialog.bot.account(self._platform, self._role)
        self._set_info(info)

    def _set_info(self, info: AccountInfo | None) -> None:
        self._copy_link.hide()
        if info:
            self._status.setText(f"✅ <b>{info.display_name}</b> <span style='color:#6b7280'>({info.login})</span>")
            self._connect.setText(_("Change account"))
        else:
            self._status.setText(_("<span style='color:#6b7280'>Not connected</span>"))
            self._connect.setText(_("Connect"))
        self._forget.setEnabled(info is not None)

    def _on_connect_clicked(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            return
        if not self._dialog.save_platform_settings(self._platform):
            return
        self._task = asyncio.ensure_future(self._authorize())

    async def _authorize(self) -> None:
        self._connect.setText(_("Cancel"))
        self._forget.setEnabled(False)
        self._status.setText(
            _("🌐 Sign in in the browser with the <b>{0}</b> account…").format(self._role.label.lower())
        )
        name = self._platform.label
        try:
            info = await self._dialog.bot.authorize(self._platform, self._role, self._show_code)
            self._set_info(info)
            if self._dialog.bot.platforms[self._platform].is_connected:
                self._dialog.note(_("Reconnect {0} to use the new account.").format(name))
        except asyncio.CancelledError:
            self.refresh()
        except asyncio.TimeoutError:
            self.refresh()
            QMessageBox.warning(self, name, _("Sign-in took too long."))
        except PlatformError as exc:
            self.refresh()
            QMessageBox.warning(self, name, str(exc))
        except Exception as exc:
            log.exception("Error autorizando cuenta %s de %s", self._role.value, name)
            self.refresh()
            QMessageBox.critical(self, name, _("Unexpected error ({0}).").format(type(exc).__name__))

    def _show_code(self, code: str, url: str) -> None:
        """Twitch (Device Code): el código que el usuario debe confirmar en twitch.tv/activate."""
        self._code_url = url
        self._status.setText(
            _("Code: <b style='font-size:15px; letter-spacing:2px'>{0}</b><br>Confirm it at <a href='{1}'>twitch.tv/activate</a> with the <b>{2}</b> account. Another account shows up? Copy the link into a private window.").format(escape(code), escape(url, quote=True), self._role.label.lower())
        )
        self._copy_link.show()

    def _on_forget(self) -> None:
        answer = QMessageBox.question(
            self, _("Forget account"), _("Remove the saved sign-in of the {0} account?").format(self._role.label.lower())
        )
        if answer == QMessageBox.Yes:
            self._dialog.bot.forget(self._platform, self._role)
            self.refresh()

    def cancel(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()


class SettingsDialog(ModalDialog):
    update_found = Signal(object)  # UpdateInfo
    restart_requested = Signal()
    tray_changed = Signal(bool)

    def __init__(self, bot: AlpekaBot, parent=None) -> None:
        super().__init__(_("Settings"), _("Twitch and Kick accounts, general options and updates."),
                         "settings", parent, width=720)
        self.bot = bot
        self._update_task: asyncio.Task | None = None

        tabs = QTabWidget()
        self._rows: list[_AccountRow] = []
        tabs.addTab(self._build_accounts_tab(), t.icon("users", t.ACCENT), _("Accounts"))
        tabs.addTab(self._build_general_tab(), t.icon("settings", t.TEXT_2), _("General"))
        tabs.addTab(self._build_updates_page(), t.icon("download", t.TEXT_2), _("Updates"))
        tabs.setMinimumHeight(480)

        self._note = QLabel()
        self._note.setStyleSheet(f"color:{t.AMBER}")
        self._note.setWordWrap(True)
        self._note.hide()

        self.body.addWidget(tabs)
        self.body.addWidget(self._note)
        self.footer.addWidget(button(_("Close"), slot=self.reject))
        self.footer.addStretch(1)
        self.footer.addWidget(button(_("Save"), "check", "primary", self._on_save))

    # --------------------------------------------------------------- pestañas
    @staticmethod
    def _scrolled(*widgets: QWidget) -> QScrollArea:
        """Una pestaña con desplazamiento: las tarjetas una debajo de otra."""
        page = QWidget()
        lay = QVBoxLayout(page)
        for w in widgets:
            lay.addWidget(w)
        lay.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(page)
        return area

    def _build_accounts_tab(self) -> QWidget:
        """Cuentas: un selector Twitch | Kick arriba y solo se ve la red elegida (la pestaña es una sola)."""
        pages = {"twitch": self._scrolled(self._build_twitch_tab()), "kick": self._scrolled(self._build_kick_tab())}
        self._network = ChipGroup([("Twitch", "twitch", "tv"), ("Kick", "kick", "zap")])
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.addWidget(self._network, 0, Qt.AlignLeft)
        for page in pages.values():
            lay.addWidget(page, 1)
        # Ya con padre: si se muestran antes, Windows las abre un instante como ventanas sueltas
        pages["kick"].hide()
        self._network.changed.connect(lambda key: [page.setVisible(k == key) for k, page in pages.items()])
        self._network.set_value("twitch")
        self._network_pages = pages
        return tab

    def _build_general_tab(self) -> QScrollArea:
        """Opciones generales de la app: el idioma."""
        self._language = QComboBox()
        self._language.addItem(_("Automatic (same as Windows)"), "")
        for code, name in LANGUAGES.items():
            self._language.addItem(name, code)
        self._language.setCurrentIndex(max(0, self._language.findData(self.bot.config.ui.language)))
        self._language_note = QLabel()
        self._language_note.setWordWrap(True)
        self._language_note.setStyleSheet(f"color:{t.AMBER}")
        self._restart_button = button(_("Restart now"), slot=self.restart_requested.emit)
        self._restart_button.hide()
        self._language.currentIndexChanged.connect(self._on_language)
        box = QGroupBox(_("Language"))
        lay = QVBoxLayout(box)
        lay.addWidget(self._language)
        lay.addWidget(self._language_note)
        lay.addWidget(self._restart_button, 0, Qt.AlignLeft)

        self._avatars = Toggle(self.bot.config.ui.chat_avatars)
        self._avatars.toggled.connect(self.bot.set_chat_avatars)
        avatars_note = QLabel(_("The pictures come from Twitch and Kick and are kept on this computer for 30 days."))
        avatars_note.setWordWrap(True)
        avatars_note.setStyleSheet(f"color:{t.TEXT_3}")
        chat_box = QGroupBox(_("Chat"))
        chat_lay = QVBoxLayout(chat_box)
        row = QHBoxLayout()
        row.addWidget(QLabel(_("Show profile pictures in the chat")))
        row.addStretch(1)
        row.addWidget(self._avatars)
        chat_lay.addLayout(row)
        chat_lay.addWidget(avatars_note)

        self._tray = Toggle(self.bot.config.ui.close_to_tray)
        self._tray.toggled.connect(self._on_tray)
        tray_note = QLabel(_("Use Quit in the tray menu to close AlpekaBOT completely."))
        tray_note.setWordWrap(True)
        tray_note.setStyleSheet(f"color:{t.TEXT_3}")
        bg_box = QGroupBox(_("Run in the background"))
        bg_lay = QVBoxLayout(bg_box)
        row = QHBoxLayout()
        row.addWidget(QLabel(_("Keep running in the tray when I close the window")))
        row.addStretch(1)
        row.addWidget(self._tray)
        bg_lay.addLayout(row)
        if autostart.AVAILABLE:
            self._autostart = Toggle(autostart.is_enabled())
            self._autostart.toggled.connect(autostart.set_enabled)
            row = QHBoxLayout()
            row.addWidget(QLabel(_("Start with Windows (hidden in the tray)")))
            row.addStretch(1)
            row.addWidget(self._autostart)
            bg_lay.addLayout(row)
        bg_lay.addWidget(tray_note)

        backup_box = QGroupBox(_("Backup"))
        backup_lay = QVBoxLayout(backup_box)
        backup_note = QLabel(_("Save your commands and settings in a file, or load them from one. You choose what."))
        backup_note.setWordWrap(True)
        backup_note.setStyleSheet(f"color:{t.TEXT_3}")
        backup_lay.addWidget(backup_note)
        backup_lay.addWidget(button(_("Export or import…"), "download", slot=self._open_backup), 0, Qt.AlignLeft)
        return self._scrolled(box, chat_box, bg_box, backup_box)

    def _open_backup(self) -> None:
        BackupDialog(self.bot, self.restart_requested.emit, self).open()

    def _on_tray(self, on: bool) -> None:
        self.bot.set_close_to_tray(on)
        self.tray_changed.emit(on and QSystemTrayIcon.isSystemTrayAvailable())

    def _on_language(self, _index: int) -> None:
        code = self._language.currentData()
        self.bot.set_language(code)
        changed = i18n.resolve(code) != i18n.current()
        self._language_note.setText(_("The new language is used the next time you open AlpekaBOT.") if changed else "")
        self._restart_button.setVisible(changed)

    def _build_updates_page(self) -> QScrollArea:
        """Actualizaciones: versión instalada, búsqueda y canal beta."""
        return self._scrolled(self._build_updates_tab())

    # ---------------------------------------------------------------- twitch
    def _build_twitch_tab(self) -> QGroupBox:
        cfg = self.bot.config.twitch

        help_label = QLabel(_TWITCH_HELP)
        help_label.setWordWrap(True)

        rows = [
            _AccountRow(self, Platform.TWITCH, AccountRole.BOT, _("The account that writes in the chat")),
            _AccountRow(self, Platform.TWITCH, AccountRole.STREAMER, _("Your account: the channel where the bot works")),
        ]
        self._rows += rows
        acc_box = QGroupBox("Twitch")
        acc_form = QFormLayout(acc_box)
        acc_form.addRow(help_label)
        acc_form.addRow("Bot:", rows[0])
        acc_form.addRow("Streamer:", rows[1])
        tip = QLabel(
            _("<span style='color:#6b7280'>Twitch uses the account you have open in the browser. Before connecting the <b>bot</b> one, switch account on twitch.tv or open the link in a private window; check the name that shows up here. Make the bot a moderator: /mod bot_name.</span>")
        )
        tip.setWordWrap(True)
        acc_form.addRow(tip)

        self._auto_connect = QCheckBox(_("Connect automatically when AlpekaBOT opens"))
        self._auto_connect.setChecked(cfg.auto_connect)

        acc_form.addRow(self._auto_connect)
        return acc_box

    # ------------------------------------------------------------------ kick
    @staticmethod
    def _secret_field(value: str) -> tuple[QLineEdit, QHBoxLayout]:
        edit = QLineEdit(value)
        edit.setEchoMode(QLineEdit.Password)
        show = QPushButton("👁")
        show.setFixedWidth(36)
        show.setCheckable(True)
        show.toggled.connect(lambda on: edit.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        row = QHBoxLayout()
        row.addWidget(edit)
        row.addWidget(show)
        return edit, row

    @staticmethod
    def _copy_field(edit: QLineEdit) -> QHBoxLayout:
        copy = QPushButton(_("Copy"))
        copy.clicked.connect(lambda: copy_text(edit.text()))
        row = QHBoxLayout()
        row.addWidget(edit)
        row.addWidget(copy)
        return row

    def _build_kick_tab(self) -> QGroupBox:
        cfg = self.bot.config.kick
        ngrok_help = QLabel(
            _("<b>1. ngrok</b> (free): sign up at <a href='https://dashboard.ngrok.com/signup'>ngrok.com</a>, copy your <a href='https://dashboard.ngrok.com/get-started/your-authtoken'>Authtoken</a> and claim your <b>free static domain</b> in <a href='https://dashboard.ngrok.com/domains'>Domains</a>.")
        )
        kick_help = QLabel(
            _("<b>2. Kick app</b>: at <a href='https://kick.com/settings/developer'>kick.com → Settings → Developer</a> create an app with your streamer account:<br>• <b>Redirect URL</b> and <b>Webhook URL</b>: copy the ones below and turn on <i>Enable Webhooks</i>.<br>• <b>Scopes</b>: user:read, channel:read, chat:write, events:subscribe, moderation:ban, moderation:chat_message:manage.<br>• Copy the <b>Client ID</b> and the <b>Client Secret</b> here.")
        )
        for lbl in (ngrok_help, kick_help):
            lbl.setOpenExternalLinks(True)
            lbl.setWordWrap(True)

        self._ngrok_token, ngrok_token_row = self._secret_field(
            credentials.get_secret(kick_auth.NGROK_TOKEN_KEY) or "")
        self._ngrok_domain = QLineEdit(cfg.ngrok_domain)
        self._ngrok_domain.setPlaceholderText("mi-bot.ngrok-free.app")
        self._webhook_url = QLineEdit()
        self._webhook_url.setReadOnly(True)
        self._ngrok_domain.textChanged.connect(self._update_webhook_url)
        self._update_webhook_url()

        self._kick_id = QLineEdit(cfg.client_id)
        self._kick_secret, kick_secret_row = self._secret_field(kick_auth.get_client_secret())
        self._kick_redirect = QLineEdit(cfg.redirect_url)

        box = QGroupBox(_("Connecting to Kick"))
        form = QFormLayout(box)
        form.addRow(ngrok_help)
        form.addRow(_("ngrok Authtoken:"), ngrok_token_row)
        form.addRow(_("ngrok domain:"), self._ngrok_domain)
        form.addRow(kick_help)
        form.addRow("Redirect URL:", self._copy_field(self._kick_redirect))
        form.addRow("Webhook URL:", self._copy_field(self._webhook_url))
        form.addRow("Client ID:", self._kick_id)
        form.addRow("Client Secret:", kick_secret_row)

        rows = [
            _AccountRow(self, Platform.KICK, AccountRole.BOT, _("The Kick account that writes in the chat")),
            _AccountRow(self, Platform.KICK, AccountRole.STREAMER, _("Your Kick account: the channel where the bot works")),
        ]
        self._rows += rows
        acc_box = QGroupBox("Kick")
        acc_form = QFormLayout(acc_box)
        acc_form.addRow("Bot:", rows[0])
        acc_form.addRow("Streamer:", rows[1])
        tip = QLabel(
            _("<span style='color:#6b7280'>Kick signs in with the account you have open in the browser. Before connecting the <b>bot</b> one, sign out of kick.com (or sign in with the bot account); check the name that shows up here. Make the bot a moderator of your channel.</span>")
        )
        tip.setWordWrap(True)
        acc_form.addRow(tip)

        shared_help = QLabel(
            _("<b style='color:{0}'>White list only.</b> Just sign in with your two accounts: AlpekaBOT uses its own Kick app and server, with no ngrok or keys. Your channel must be on the administrator's <b>white list</b>: if it says it is not when you connect, send them your channel name.").format(t.AMBER)
        )
        shared_help.setWordWrap(True)
        self._kick_own = QCheckBox(_("Use my own Kick app and ngrok"))
        self._kick_own.setChecked(cfg.use_own_app)

        def on_own(checked: bool) -> None:
            box.setVisible(checked)
            shared_help.setVisible(not checked)

        self._kick_own.toggled.connect(on_own)
        # Estado inicial solo ocultando (shared_help aún no tiene padre: mostrarlo abriría una ventana suelta)
        (shared_help if cfg.use_own_app else box).hide()

        # Lo avanzado (app propia y ngrok) queda plegado: casi nadie lo usa
        advanced = QWidget()
        adv_lay = QVBoxLayout(advanced)
        adv_lay.setContentsMargins(0, 0, 0, 0)
        adv_lay.addWidget(self._kick_own)
        adv_lay.addWidget(box)
        fold = QToolButton()
        fold.setText(_("Advanced"))
        fold.setCheckable(True)
        fold.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)

        def on_fold(open_: bool) -> None:
            advanced.setVisible(open_)
            fold.setArrowType(Qt.DownArrow if open_ else Qt.RightArrow)

        fold.toggled.connect(on_fold)
        fold.setChecked(cfg.use_own_app)
        on_fold(cfg.use_own_app)
        acc_form.insertRow(0, shared_help)
        acc_form.addRow(fold)
        acc_form.addRow(advanced)
        return acc_box

    def _update_webhook_url(self) -> None:
        domain = normalize_domain(self._ngrok_domain.text())
        self._webhook_url.setText(f"https://{domain}{WEBHOOK_PATH}" if domain else "")

    def _save_kick(self) -> bool:
        cfg = self.bot.config.kick
        own = self._kick_own.isChecked()
        changed = own != cfg.use_own_app
        if not own:
            cfg.use_own_app = False
            self.bot.config.save()
            if changed and self.bot.platforms[Platform.KICK].is_connected:
                self.note(_("Reconnect Kick to apply the changes."))
            return True
        client_id = self._kick_id.text().strip()
        secret = self._kick_secret.text().strip()
        redirect = self._kick_redirect.text().strip()
        token = self._ngrok_token.text().strip()
        domain = normalize_domain(self._ngrok_domain.text())
        missing = [n for n, v in (("Client ID", client_id), ("Client Secret", secret),
                                  (_("ngrok Authtoken"), token), (_("ngrok domain"), domain)) if not v]
        if missing:
            QMessageBox.warning(self, "Kick", _("Missing: ") + ", ".join(missing) + ".")
            return False
        if not redirect.startswith("http://localhost:"):
            QMessageBox.warning(self, "Kick", _("The Redirect URL must look like http://localhost:PORT/callback"))
            return False
        cfg.use_own_app = True
        cfg.client_id, cfg.redirect_url, cfg.ngrok_domain = client_id, redirect, domain
        kick_auth.set_client_secret(secret)
        credentials.set_secret(kick_auth.NGROK_TOKEN_KEY, token)
        self.bot.config.save()
        if self.bot.platforms[Platform.KICK].is_connected:
            self.note(_("Reconnect Kick to apply the changes."))
        return True

    # ------------------------------------------------------- actualizaciones
    def _build_updates_tab(self) -> QWidget:
        self._check_btn = button(_("Check for updates"), "refresh-cw", slot=self._on_check_updates)
        self._update_status = QLabel()
        self._update_status.setWordWrap(True)
        if not IS_FROZEN:
            self._check_btn.setEnabled(False)
            self._update_status.setText(_("Running from the source code: it updates with git."))
        box = QGroupBox("AlpekaBOT")
        lay = QVBoxLayout(box)
        lay.addWidget(QLabel(_("Installed version: <b>{0}</b>").format(__version__)))
        lay.addWidget(QLabel(_("The app looks for new versions when it opens and always asks before installing them.")))
        row = QHBoxLayout()
        row.addWidget(self._check_btn)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(self._update_status)

        self._beta = Toggle(self.bot.config.updates.beta)
        self._beta.toggled.connect(self._on_beta_toggled)
        icon = QLabel()
        icon.setPixmap(t.pixmap("triangle-alert", t.AMBER, 22))
        title = QLabel(_("<span style='font-size:15px;font-weight:700;color:{0}'>Beta versions</span>").format(t.AMBER))
        self._beta_badge = QLabel(_("BETA ON"))
        self._beta_badge.setStyleSheet(
            f"background:{t.AMBER};color:#000;font-weight:800;font-size:11px;border-radius:9px;padding:2px 9px;")
        if not self._beta.isChecked():  # nunca show() sin padre (ventana suelta)
            self._beta_badge.hide()
        beta_row = QHBoxLayout()
        beta_row.addWidget(icon)
        beta_row.addWidget(title)
        beta_row.addWidget(self._beta_badge)
        beta_row.addStretch(1)
        beta_row.addWidget(self._beta)
        impact = QLabel(BETA_IMPACT)
        impact.setWordWrap(True)
        impact.setTextFormat(Qt.RichText)
        beta_box = QFrame()
        beta_box.setObjectName("betaCard")
        beta_box.setStyleSheet(
            f"#betaCard{{border:2px solid {t.AMBER};border-radius:12px;background:rgba(245,158,11,0.08);}}"
            "#betaCard QLabel{background:transparent;}")
        beta_lay = QVBoxLayout(beta_box)
        beta_lay.setContentsMargins(16, 14, 16, 14)
        beta_lay.setSpacing(10)
        beta_lay.addLayout(beta_row)
        beta_lay.addWidget(impact)
        page = QWidget()
        page_lay = QVBoxLayout(page)
        page_lay.setContentsMargins(0, 0, 0, 0)
        page_lay.addWidget(box)
        page_lay.addWidget(beta_box)
        return page

    def _on_beta_toggled(self, on: bool) -> None:
        if on and not self._confirm_beta():
            self._beta.setChecked(False)  # vuelve a llamar a este método con on=False
            return
        self.bot.config.updates.beta = on
        self.bot.updater.beta = on
        self.bot.config.save()
        self._beta_badge.setVisible(on)

    def _confirm_beta(self) -> bool:
        box = QMessageBox(QMessageBox.Warning, _("⚠ Turn on beta versions"),
                          _("<b style='font-size:15px'>Beta versions are tests.</b><br><br>") + BETA_IMPACT,
                          parent=self)
        box.setTextFormat(Qt.RichText)
        accept = box.addButton(_("Yes, I want the beta"), QMessageBox.AcceptRole)
        cancel = box.addButton(_("Cancel"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel)  # Enter no activa la beta por accidente
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is accept

    def _on_check_updates(self) -> None:
        self._check_btn.setEnabled(False)
        self._update_status.setText(_("Searching…"))
        self._update_task = asyncio.ensure_future(self._check_updates())

    async def _check_updates(self) -> None:
        try:
            info = await self.bot.updater.check()
        except UpdateError as exc:
            self._update_status.setText(str(exc))
        except Exception:
            log.exception("Error comprobando actualizaciones")
            self._update_status.setText(_("Unexpected error while checking for updates (see the console)."))
        else:
            if info is not None:
                self.reject()  # primero se cierra esta ventana: no se apilan ventanas modales
                self.update_found.emit(info)
                return
            updater = self.bot.updater
            if updater.beta and updater.beta_published is False:
                self._update_status.setText(_("You have the latest version. No beta is available right now."))
            else:
                self._update_status.setText(_("You have the latest version."))
        self._check_btn.setEnabled(True)

    # ------------------------------------------------------------- guardado
    def save_platform_settings(self, platform: Platform) -> bool:
        return self._save_twitch() if platform is Platform.TWITCH else self._save_kick()

    def _save_twitch(self) -> bool:
        # La app de Twitch es compartida: solo queda la preferencia de conexión automática
        self.bot.config.twitch.auto_connect = self._auto_connect.isChecked()
        self.bot.config.save()
        return True

    def _on_save(self) -> None:
        self._save_twitch()
        if not self._save_kick():  # con app propia valida los campos
            return
        log.info("Configuración guardada")
        self.accept()

    def note(self, text: str) -> None:
        self._note.setText(text)
        self._note.show()

    def done(self, result: int) -> None:
        for row in self._rows:
            row.cancel()
        if self._update_task is not None and self._update_task is not asyncio.current_task():
            self._update_task.cancel()
        super().done(result)
