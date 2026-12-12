"""Estructura de la ventana: barra lateral (logo, plataformas, menú, usuario) y barra «Sonando ahora»."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QBoxLayout,
    QButtonGroup,
    QFrame,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QWidget,
)

from ..i18n import _
from .. import __version__
from ..core.models import ConnectionState, Platform
from ..features.songs import SongStatus
from . import theme as t
from .songs_tab import Thumbnails
from .widgets import (
    Avatar,
    Dot,
    Pill,
    fmt_mmss,
    frame,
    hbox,
    icon_button,
    icon_label,
    initials,
    label,
    vbox,
)

HEADER_H = 64
FULL_W = 290     # barra lateral completa
COMPACT_W = 76   # barra lateral con solo iconos (ventana estrecha)
COMPACT_BELOW = 1100  # por debajo de este ancho de ventana la barra lateral se compacta
NO_ALIGN = Qt.AlignmentFlag(0)  # sin alineación forzada en el layout
NAV_ITEM_H = 34  # alto de cada entrada del menú: con 42 el menú no cabía sin scroll en la ventana por defecto
BOTTOM_H = 84    # alto de la tarjeta de usuario (abajo a la izquierda) y de la barra «Sonando ahora» (abajo a la derecha)
AVATAR_SIZE = 48
USER_MARGINS = (16, (BOTTOM_H - AVATAR_SIZE) // 2 - 1, 14, (BOTTOM_H - AVATAR_SIZE) // 2)  # con su borde de 1 px mide BOTTOM_H


# ================================================================ barra lateral
class NavItem(QPushButton):
    """Entrada del menú: icono + texto + contador/punto a la derecha."""

    def __init__(self, text: str, icon: str, icon_color: str | None = None) -> None:
        super().__init__()
        self.setObjectName("nav")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(NAV_ITEM_H)
        self._icon_name, self._icon_color = icon, icon_color
        self._icon = QLabel()
        self._text = QLabel(text)
        self._badge = QLabel()
        self._badge.setFixedHeight(20)
        self._badge.setAlignment(Qt.AlignCenter)
        self._badge.hide()
        self._dot = Dot(t.GREEN, 7)
        self._dot.hide()
        self._dot_on = False
        self._label = text
        self._compact = False
        for w in (self._icon, self._text, self._badge, self._dot):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        # [tope][icono][4][texto][tope][insignia][punto]: en modo compacto los topes centran el icono
        self._lay = hbox(None, self._icon, 4, self._text, None, self._badge, self._dot,
                         spacing=8, margins=(12, 0, 12, 0))
        self._lay.setStretch(0, 0)
        self.setLayout(self._lay)
        self.toggled.connect(self._restyle)
        self._restyle()

    def set_compact(self, compact: bool) -> None:
        """Compacto = solo el icono centrado (barra lateral estrecha); el texto pasa al tooltip."""
        if compact == self._compact:
            return
        self._compact = compact
        self._text.setVisible(not compact)
        self._lay.setStretch(0, 1 if compact else 0)
        self._lay.setContentsMargins(*((0, 0, 0, 0) if compact else (12, 0, 12, 0)))
        self._lay.setSpacing(0 if compact else 8)
        self.setToolTip(self._label if compact else "")
        # sin el relleno lateral del tema, para que quepa en la barra estrecha
        self.setStyleSheet("QPushButton#nav { padding: 9px 0px; }" if compact else "")
        self._sync_extras()

    def _sync_extras(self) -> None:
        """Contador y punto solo se ven con el menú ancho."""
        self._badge.setVisible(bool(self._badge.text()) and not self._compact)
        self._dot.setVisible(self._dot_on and not self._compact)

    def _restyle(self) -> None:
        on, enabled = self.isChecked(), self.isEnabled()
        color = "#ffffff" if on else (t.TEXT_2 if enabled else t.TEXT_4)
        icon_color = self._icon_color if (self._icon_color and enabled) else color
        self._icon.setPixmap(t.pixmap(self._icon_name, icon_color, 18))
        self._text.setStyleSheet(f"color: {color}; font-size: 14px; {'font-weight: 600;' if on else ''}")

    def changeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self._restyle()

    def set_badge(self, text: str, color: str = t.TEXT_3, filled: bool = False) -> None:
        self._badge.setText(text)
        self._sync_extras()
        bg = t.alpha(color, 0.15) if filled else t.BG_800
        border = t.alpha(color, 0.5) if filled else t.BORDER
        self._badge.setStyleSheet(
            f"background: {bg}; border: 1px solid {border}; border-radius: 9px; color: {color};"
            f" font-family: '{t.MONO}'; font-size: 11px; font-weight: 600; padding: 1px 7px;"
        )

    def set_dot(self, color: str | None) -> None:
        self._dot_on = color is not None
        self._sync_extras()
        if color:
            self._dot.set_color(color)


class PlatformCard(QFrame):
    """«● Twitch #loon_vt   ONLINE»."""

    _STATES = {  # estado -> (texto, color o None = color de la plataforma)
        ConnectionState.DISCONNECTED: ("OFFLINE", t.TEXT_3),
        ConnectionState.CONNECTING: ("CONECTANDO", t.AMBER),
        ConnectionState.CONNECTED: ("ONLINE", None),
        ConnectionState.ERROR: ("ERROR", t.RED),
    }

    def __init__(self, platform: Platform) -> None:
        super().__init__()
        self.platform = platform
        self._color = t.PLATFORM_COLORS[platform.value]
        self._dot = Dot(self._color, 8)
        self._name = QLabel()
        self._name.setStyleSheet(f"font-family: '{t.MONO}'; font-size: 12px;")
        self._pill = Pill("OFFLINE", t.TEXT_3, size=10)
        # [tope][punto][nombre][tope][pill]: en modo compacto el primer tope centra el punto
        self._lay = hbox(None, self._dot, self._name, None, self._pill, spacing=8, margins=(12, 9, 10, 9))
        self._lay.setStretch(0, 0)
        self.setLayout(self._lay)
        self._state = ConnectionState.DISCONNECTED
        self._live = False
        self._channel = ""
        self._compact = False
        self._render()

    def set_compact(self, compact: bool) -> None:
        """Compacto = solo el punto de color (el estado y el canal van en el tooltip)."""
        if compact == self._compact:
            return
        self._compact = compact
        self._name.setVisible(not compact)
        self._pill.setVisible(not compact)
        self._lay.setContentsMargins(*((0, 12, 0, 12) if compact else (12, 9, 10, 9)))
        self._lay.setStretch(0, 1 if compact else 0)
        self._lay.setSpacing(0 if compact else 8)
        self._render()

    def set_channel(self, channel: str) -> None:
        self._channel = channel
        self._render()

    def set_state(self, state: ConnectionState, detail: str = "") -> None:
        self._state = state
        if state is not ConnectionState.CONNECTED:
            self._live = False
        self._detail = detail
        self._render()

    def set_live(self, live: bool) -> None:
        self._live = live
        self._render()

    def _render(self) -> None:
        text, color = self._STATES[self._state]
        color = color or self._color
        active = self._state is ConnectionState.CONNECTED
        if self._live and active:
            text = "LIVE"
        self._pill.set(text, color)
        self._dot.set_color(self._color if active else t.TEXT_4)
        channel = f"#{self._channel}" if self._channel and self.platform is Platform.TWITCH else self._channel
        name_color = self._color if (self.platform is Platform.KICK and active) else t.TEXT
        self._name.setText(f"<span style='color:{name_color}'>{self.platform.label}</span> "
                           f"<span style='color:{t.TEXT_2}'>{channel}</span>")
        if self._compact:
            who = f"{self.platform.label} {channel}".strip()
            detail = getattr(self, "_detail", "")
            self.setToolTip(f"{who}: {text.capitalize()}" + (f"\n{detail}" if detail else ""))
        else:
            self.setToolTip(getattr(self, "_detail", ""))
        border = t.alpha(self._color, 0.45) if active else t.BORDER
        bg = t.alpha(self._color, 0.06) if active else t.BG_850
        self.setStyleSheet(f"PlatformCard {{ background: {bg}; border: 1px solid {border}; border-radius: 10px; }}")


class Sidebar(QFrame):
    page_requested = Signal(str)       # clave de la página
    settings_requested = Signal()
    power_requested = Signal()         # botón de apagado: abre el modal de conexiones
    profile_requested = Signal(QPoint)  # clic en la tarjeta de usuario (posición global): elegir la cuenta

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("sidebar")
        self.compact = False
        self.setFixedWidth(FULL_W)

        # logo (zona de arrastre de la ventana)
        logo_box = QLabel()
        logo_box.setFixedSize(34, 34)
        logo_box.setAlignment(Qt.AlignCenter)
        ratio = self.devicePixelRatioF()
        mascot = QPixmap(str(t.ASSETS / "brand" / "mascot-head.png")).scaled(
            round(34 * ratio), round(34 * ratio), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        mascot.setDevicePixelRatio(ratio)
        logo_box.setPixmap(mascot)
        self._logo_title = label("ALPEKABOT", size=15, bold=True, mono=True)
        self._logo_version = Pill(f"v{__version__}", t.TEXT_3, bg=0.08, border=0.3, size=10, bold=False)
        self.logo = QWidget()
        self.logo.setFixedHeight(HEADER_H)
        self._logo_lay = hbox(None, logo_box, 4, self._logo_title, self._logo_version, None,
                              spacing=8, margins=(18, 0, 12, 0))
        self._logo_lay.setStretch(0, 0)
        self.logo.setLayout(self._logo_lay)

        self.cards = {p: PlatformCard(p) for p in Platform}

        self.items: dict[str, NavItem] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        nav = vbox(spacing=2, margins=(12, 0, 12, 0))
        self._section_labels: list[QLabel] = []
        sections = [
            (_("MAIN SECTION"), [("chat", _("Live chat"), "message-square", None),
                                   ("stream", _("Live"), "radio", None),
                                   ("commands", _("Commands"), "terminal", None),
                                   ("timers", _("Timers"), "clock", None),
                                   ("songs", _("Songs & requests"), "music", t.AMBER),
                                   ("tts", _("Text to voice"), "audio-lines", None)]),
            (_("AUTOMATION"), [("moderation", _("Moderation & filters"), "shield", None),
                                ("vtube", "VTube Studio", "smile", None),
                                ("discord", "Discord", "send", None),
                                ("assistant", _("Voice assistant"), "sparkles", None)]),
            ("SISTEMA", [("settings", _("Settings"), "settings", None),
                         ("console", _("Console & logs"), "terminal", None)]),
        ]
        for title_text, entries in sections:
            section = label(title_text, "sideSection")
            self._section_labels.append(section)
            nav.addWidget(section)
            for key, text, icon, color in entries:
                item = NavItem(text, icon, color)
                self.items[key] = item
                if key == "settings":
                    item.setCheckable(False)
                    item.clicked.connect(self.settings_requested.emit)
                else:
                    self._group.addButton(item)
                    item.clicked.connect(lambda _checked=False, k=key: self.page_requested.emit(k))
                nav.addWidget(item)

        # usuario (decorativo)
        self._avatar = Avatar("?", AVATAR_SIZE, t.ACCENT_SOFT, t.alpha(t.ACCENT, 0.15), t.alpha(t.ACCENT, 0.5))
        self._name, self._has_photo = "?", False
        self._user = label(_("No account"), size=15, bold=True)
        self._presence_dot = Dot(t.TEXT_3, 7)
        self._presence_text = label("", size=11, mono=True)
        self._presence = QWidget()
        self._presence.setLayout(hbox(self._presence_dot, self._presence_text, None, spacing=6))
        power = icon_button("power", _("Connections: connect or disconnect Twitch and Kick"), self.power_requested.emit,
                            t.TEXT_3, 17, "iconBox")
        power.setFocusPolicy(Qt.NoFocus)
        self._power = power
        self._user_lay = hbox(self._avatar, vbox(None, self._user, self._presence, None, spacing=2), None, power,
                              spacing=12, margins=USER_MARGINS)
        user_box = frame("userCard", self._user_lay)
        user_box.setStyleSheet(f"QFrame#userCard {{ border-top: 1px solid {t.BORDER}; }}")
        user_box.setCursor(Qt.PointingHandCursor)
        user_box.setToolTip(_("Click to choose which account is shown (Twitch or Kick)"))
        user_box.installEventFilter(self)
        self._user_box = user_box

        cards = vbox(*self.cards.values(), spacing=8, margins=(14, 4, 14, 8))
        # tarjetas y menú van en un área con scroll: en una ventana muy baja el menú no obliga a crecerla
        self._nav_lay, self._cards_lay = nav, cards
        middle = QWidget()
        middle.setObjectName("sideScroll")
        middle.setLayout(vbox(10, cards, frame("hline"), 4, nav, None, spacing=0))
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(middle)
        area.setStyleSheet("QScrollArea { background: transparent; border: none; }"
                           " QWidget#sideScroll { background: transparent; }")
        area.viewport().setAutoFillBackground(False)
        side = vbox(self.logo, frame("hline"), area, user_box, spacing=0)
        side.setStretchFactor(area, 1)  # el menú se lleva la altura sobrante; la tarjeta de usuario solo mide lo suyo
        self.setLayout(side)
        self.set_presence(False)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt)
        if obj is getattr(self, "_user_box", None) and event.type() == QEvent.MouseButtonRelease                 and event.button() == Qt.LeftButton:
            self.profile_requested.emit(event.globalPosition().toPoint())
        return super().eventFilter(obj, event)

    def set_compact(self, compact: bool) -> None:
        """Ventana estrecha: la barra lateral pasa a solo iconos (los textos van en tooltips)."""
        if compact == self.compact:
            return
        self.compact = compact
        self.setFixedWidth(COMPACT_W if compact else FULL_W)
        self._logo_title.setVisible(not compact)
        self._logo_version.setVisible(not compact)
        self._logo_lay.setStretch(0, 1 if compact else 0)
        self._logo_lay.setContentsMargins(*((0, 0, 0, 0) if compact else (18, 0, 12, 0)))
        self._nav_lay.setContentsMargins(*((10, 0, 10, 0) if compact else (12, 0, 12, 0)))
        self._cards_lay.setContentsMargins(*((12, 4, 12, 8) if compact else (14, 4, 14, 8)))
        for item in self.items.values():
            item.set_compact(compact)
        for card in self.cards.values():
            card.set_compact(compact)
        for section in self._section_labels:
            section.setVisible(not compact)
        # usuario: avatar encima del botón de conexiones, sin textos
        self._user.setVisible(not compact)
        self._presence.setVisible(not compact)
        lay = self._user_lay
        lay.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
        lay.setContentsMargins(*((0, 12, 0, 12) if compact else USER_MARGINS))
        lay.setSpacing(8 if compact else 12)
        lay.setStretch(2, 0 if compact else 1)  # el tope entre textos y botón no debe estirar la tarjeta en vertical
        align = Qt.AlignHCenter if compact else NO_ALIGN
        lay.setAlignment(self._avatar, align)
        lay.setAlignment(self._power, align)
        self._user_box.setToolTip(
            _("{0}: click to choose the account that is shown").format(self._user.text()) if compact
            else _("Click to choose which account is shown (Twitch or Kick)"))

    def select(self, key: str) -> None:
        if key in self.items:
            self.items[key].setChecked(True)

    def set_user(self, name: str) -> None:
        self._user.setText(name or _("No account"))
        if self.compact:
            self._user_box.setToolTip(_("{0}: click to choose the account that is shown").format(self._user.text()))
        self._name = name or "?"
        if not self._has_photo:
            self._avatar.setText(initials(self._name))

    def set_avatar(self, path) -> None:
        """Foto de perfil del streamer en lugar de las iniciales (``None`` = iniciales)."""
        pix = QPixmap(str(path)) if path else QPixmap()
        self._has_photo = not pix.isNull()
        if self._has_photo:
            self._avatar.set_image(pix)
        else:
            self._avatar.clear_image(self._name)

    def set_presence(self, online: bool) -> None:
        color = t.GREEN if online else t.TEXT_3
        self._presence_dot.set_color(color)
        self._presence_text.setText(f"<span style='color:{color}'>{_("Online") if online else _("Disconnected")}</span>")


# ============================================================ barra inferior
COVER_SIZE = 54  # cuadro de la portada (o el disco) en la barra «Sonando ahora»
INFO_MAX_W = 430  # ancho máximo del bloque título/estado
VOLUME_MIN_BAR_W = 800  # con la barra más estrecha se oculta el volumen


class NowPlayingBar(QFrame):
    play_pause = Signal()
    previous = Signal()
    skip = Signal()
    stop = Signal()
    volume_changed = Signal(int)
    console_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("nowBar")
        self.setFixedHeight(BOTTOM_H)
        self.setStyleSheet(f"QFrame#nowBar {{ background: {t.BG_950}; border-top: 1px solid {t.BORDER}; }}")
        self._disc = disc = QLabel()
        disc.setFixedSize(COVER_SIZE, COVER_SIZE)
        disc.setAlignment(Qt.AlignCenter)
        self._cover_id = ""
        self._show_cover(None)
        self._pill = Pill(_("WAITING"), t.TEXT_3, size=10)
        self._by = label("", color=t.TEXT_3, size=11, mono=True)
        self._title = label(_("Nothing playing"), size=15, bold=True)
        self._title_full = _("Nothing playing")
        self._by.setMinimumWidth(0)  # «Pedida por: …» se recorta si falta sitio (sigue con su ancho natural)
        self._title.setMinimumWidth(0)  # el título va en un vbox: Ignored + _elide_texts lo recortan
        self._title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        info = QWidget()
        info.setMinimumWidth(110)
        info.setMaximumWidth(INFO_MAX_W)
        info.setLayout(vbox(hbox(self._pill, self._by, None, spacing=8), self._title, spacing=4))

        self._prev = prev = icon_button("skip-back", _("Previous song"), self.previous.emit, t.TEXT_2, 18)
        self._play = icon_button("play", _("Play / pause"), self.play_pause.emit, "#ffffff", 16, "playBtn")
        self._play.setFixedSize(QSize(40, 40))
        nxt = icon_button("skip-forward", _("Skip"), self.skip.emit, t.TEXT_2, 18)
        stop = icon_button("x", _("Stop"), self.stop.emit, t.TEXT_2, 18)
        self._cur = label("00:00", color=t.TEXT_3, size=11, mono=True)
        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.setRange(0, 1000)
        self._total = label("--:--", color=t.TEXT_3, size=11, mono=True)
        center = QWidget()
        center.setLayout(vbox(hbox(None, prev, self._play, nxt, stop, None, spacing=14),
                              hbox(self._cur, self._bar, self._total, spacing=10), spacing=4))

        self._volume = QSlider(Qt.Horizontal)
        self._volume.setRange(0, 100)
        self._volume.setFixedWidth(110)
        self._volume.sliderReleased.connect(lambda: self.volume_changed.emit(self._volume.value()))
        sep = QFrame()
        sep.setFixedSize(1, 28)
        sep.setStyleSheet(f"background: {t.BORDER};")
        console = icon_button("terminal", _("Console & logs"), self.console_requested.emit, t.ACCENT_SOFT, 17, "iconBox")
        self._vol_icon = icon_label("volume-2", t.TEXT_2, 18)
        self._vol_sep = sep
        lay = hbox(disc, info, center, self._vol_icon, self._volume, 8, sep, 8, console,
                   spacing=14, margins=(20, 0, 18, 0))
        for w in (disc, info, center, self._vol_icon, self._volume, sep, console):
            lay.setAlignment(w, Qt.AlignVCenter)  # alto fijo: cada pieza centrada
        lay.setStretchFactor(info, 2)
        lay.setStretchFactor(center, 3)
        self.setLayout(lay)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        # barra estrecha: sin volumen (se cambia desde Canciones); el título se recorta al ancho que quede
        show_volume = self.width() >= VOLUME_MIN_BAR_W
        for w in (self._vol_icon, self._volume, self._vol_sep):
            w.setVisible(show_volume)
        self._elide_texts()

    def _elide_texts(self) -> None:
        self._title.setText(self._title.fontMetrics().elidedText(
            self._title_full, Qt.ElideRight, max(20, self._title.width())))

    def _show_cover(self, song) -> None:
        """Portada de YouTube en el cuadro del disco (mientras llega, o si falla, el icono del disco)."""
        video_id = song.video_id if song is not None else ""
        if video_id and video_id == self._cover_id:  # pausar o cambiar el volumen no la recarga
            return
        self._cover_id = video_id
        self._disc.setProperty("thumb_id", "")  # descarta una portada anterior que aún no llegó
        self._disc.setPixmap(t.pixmap("disc", t.ACCENT_SOFT, 22))
        self._disc.setStyleSheet(f"background: {t.BG_850}; border: 1px solid {t.BORDER}; border-radius: 10px;")
        if video_id:
            Thumbnails.load(self._disc, video_id, COVER_SIZE, radius=10)

    def set_status(self, st: SongStatus) -> None:
        s = st.current
        self._show_cover(s)
        if s is None:
            self._pill.set(_("WAITING"), t.TEXT_3)
            self._by.setText("")
            self._title_full = _("Nothing playing")
            self._elide_texts()
            self._title.setToolTip("")
            self.set_progress(0, 0)
        else:
            self._pill.set(_("PAUSED") if st.paused else _("NOW PLAYING"), t.AMBER if st.paused else t.ACCENT_SOFT)
            self._by.setText(_("Reserve list") if st.from_backup or not s.requested_by
                             else _("Asked by: <span style='color:{0}'>{1}</span>").format(t.TEXT_2, s.requested_by))
            self._title_full = s.title
            self._elide_texts()
            self._title.setToolTip(s.title)
        self._play.setIcon(t.icon("pause" if s is not None and not st.paused else "play", "#ffffff", 16))
        self._prev.setEnabled(st.has_previous)
        if not self._volume.isSliderDown():
            self._volume.setValue(st.volume)

    def set_progress(self, pos: float, dur: float) -> None:
        self._cur.setText(fmt_mmss(pos))
        self._total.setText(fmt_mmss(dur) if dur else "--:--")
        self._bar.setValue(int(1000 * pos / dur) if dur else 0)
