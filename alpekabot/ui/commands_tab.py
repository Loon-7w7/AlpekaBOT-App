"""Página «Comandos»: filtros, variables, tarjetas de comandos y modal para crear/editar."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QWidget,
)

from ..core.models import Permission, Platform
from ..features.commands import MAX_REPLY_LEN, Command, CommandRepository, parse_aliases
from ..i18n import _
from . import theme as t
from .pager import Pager
from .widgets import (
    copy_text,
    StatLine,
    ChipGroup,
    Dot,
    FlowLayout,
    ModalDialog,
    Pill,
    PlatformPicker,
    SearchBox,
    FlexWidth,
    Toggle,
    button,
    clear_layout,
    frame,
    hbox,
    icon_button,
    icon_label,
    label,
    platforms_text,
    section_header,
    soon,
    vbox,
)

VARIABLES = ["$user", "$target", "$args", "$count", "$channel", "$uptime", "$game", "$title",
             "$platform", "$random(1,100)", "$pick(a|b|c)", "$readapi(https://…)"]

PERMISSION_STYLE = {  # permiso -> (texto corto, icono, color)
    Permission.EVERYONE: (_("Everyone"), "users", t.TEXT_2),
    Permission.SUBSCRIBER: (_("Subs"), "star", t.ACCENT_SOFT),
    Permission.VIP: ("VIP", "gem", t.PINK),
    Permission.MODERATOR: ("MOD", "shield", t.BLUE),
    Permission.BROADCASTER: ("Streamer", "crown", t.GOLD),
}

# Comandos internos: nombre -> (argumentos, descripción, etiqueta)
BUILTIN_INFO = {
    "sr": (_("[link/text]"), _("Adds a YouTube song to the queue."), "SongRequest"),
    "song": ("", _("Says which song is playing and who asked for it."), "SongRequest"),
    "queue": ("", _("Shows the next songs in the queue."), "SongRequest"),
    "wrongsong": ("", _("Removes your last song that is still waiting."), "SongRequest"),
    "skip": ("", _("Skips the current song."), "SongRequest"),
    "pause": ("", _("Pauses the music."), "SongRequest"),
    "play": ("", _("Resumes the music."), "SongRequest"),
    "volume": ("[0-100]", _("Shows or changes the music volume."), "SongRequest"),
    "clearqueue": ("", _("Empties the song queue."), "SongRequest"),
    "addcmd": (_("!name answer"), _("Creates a command from chat."), _("Management")),
    "editcmd": (_("!name answer"), _("Changes what a command answers."), _("Management")),
    "delcmd": (_("!name"), _("Deletes a command."), _("Management")),
    "timeout": (_("user [10m] [reason]"), _("Mutes a user for a while (10 minutes if you give no time)."), _("Moderation")),
    "ban": (_("user [reason]"), _("Blocks a user for good."), _("Moderation")),
    "unban": (_("user"), _("Removes the block or mute from a user."), _("Moderation")),
    "permit": (_("user"), _("Lets a user send one link for one minute."), _("Moderation")),
    "skiptts": ("", _("Stops the voice message that is playing."), "TTS"),
    "title": (_("[twitch|kick] [title]"), _("Shows the stream title; mods can change it."), _("Live")),
    "clip": ("", _("Makes a clip of the Twitch stream (only while live; 30 seconds between clips)."), _("Live")),
    "schedule": ("", _("Shows the next planned streams from the Twitch schedule."), _("Live")),
    "game": (_("[twitch|kick] [category]"), _("Shows the category; mods can change it."), _("Live")),
}
_TAG_COLORS = {"SongRequest": t.AMBER, _("Management"): t.ACCENT_SOFT, _("Moderation"): t.ORANGE, "TTS": t.GREEN,
               _("Live"): t.ACCENT}


def permission_pill(p: Permission) -> Pill:
    text, _icon, color = PERMISSION_STYLE[p]
    return Pill(text, color, bg=0.08, border=0.35, size=11, bold=False)


def scroll_page(inner_layout) -> QScrollArea:
    inner = QWidget()
    inner.setLayout(inner_layout)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    # La barra siempre presente: si aparece y desaparece según el alto (listas que se reajustan al
    # estrechar la ventana), cambia el ancho útil y el contenido parpadea en bucle.
    area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
    area.setWidget(inner)
    return area


def platform_line(platforms: frozenset[Platform]) -> QWidget:
    text, color = platforms_text(platforms)
    w = QWidget()
    w.setLayout(hbox(Dot(color, 6), label(text, color=color, size=11, mono=True), None, spacing=6))
    return w


class VariablesBar(QFrame):
    """«</> VARIABLES: $user $target …» — clic para copiar (o insertar en un editor)."""

    def __init__(self, variables: list[str], on_click=None, hint: str = _("Click a variable to copy it"),
                 title: str = "&lt;/&gt; VARIABLES:") -> None:
        super().__init__()
        self.setObjectName("card")
        flow = FlowLayout(8)
        for v in variables:
            b = button(v, object_name="varChip")
            b.clicked.connect(lambda _checked=False, var=v: (on_click or copy_text)(var))
            flow.addWidget(b)
        chips = QWidget()
        chips.setLayout(flow)
        head = label(title, size=12, bold=True, mono=True, color=t.ACCENT_SOFT)
        row = hbox(head, chips, spacing=12, margins=(16, 10, 16, 10))
        row.setStretchFactor(chips, 1)
        row.setAlignment(head, Qt.AlignTop)
        if hint:
            h = label(hint, color=t.TEXT_3, size=11, mono=True)
            h.setStyleSheet(h.styleSheet() + " font-style: italic;")
            row.addWidget(h, 0, Qt.AlignTop)
        self.setLayout(row)


def clip_label(lbl: QLabel) -> QLabel:
    """Etiqueta de una línea que se recorta al ancho disponible. Sin salto de línea: una etiqueta que
    cambia de alto al estrechar la ventana hace aparecer y desaparecer el scroll y parpadea."""
    lbl.setMinimumWidth(0)
    lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return lbl


class ElidedLabel(QLabel):
    """Etiqueta de una línea que recorta con «…» según el ancho disponible."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self._full = text
        self.setText(text)  # hasta el primer resize se ve completo
        self.setToolTip(text)
        self.setMinimumWidth(80)

    # El tamaño que pide se calcula con el texto COMPLETO: si dependiera del texto ya recortado,
    # al recortarlo pediría menos, el layout le daría otro ancho, volvería a recortarlo… y la
    # ventana entraba en bucle al encogerla (parpadeo en Comandos y Timers).
    def sizeHint(self) -> QSize:  # noqa: N802 (Qt)
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 2, super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt)
        return QSize(self.minimumWidth(), super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(40, self.width())))


# ======================================================================= filas
class CommandRow(QFrame):
    def __init__(self, page: "CommandsTab", cmd: Command) -> None:
        super().__init__()
        self.setObjectName("row")
        color = t.TEXT if cmd.enabled else t.TEXT_3
        left = FlexWidth(230)
        left.setLayout(vbox(label(f"!{cmd.name}", size=16, bold=True, mono=True, color=color),
                            platform_line(cmd.platforms), spacing=6))

        response = ElidedLabel(cmd.response)
        response.setStyleSheet(f"font-size: 14px; color: {color};")
        uses = f"{cmd.use_count:,}".replace(",", ".")
        alias_text = f"Alias: {' '.join('!' + a for a in cmd.aliases)} &nbsp;·&nbsp; " if cmd.aliases else ""
        meta = label(f"{alias_text}Cooldown: <b style='color:{t.TEXT_2}'>{cmd.cooldown_s}s</b>"
                     f" &nbsp;·&nbsp; {uses} ejecuciones", color=t.TEXT_3, size=11, mono=True)
        clip_label(meta)
        middle = QWidget()
        middle.setLayout(vbox(response, meta, spacing=6))

        toggle = Toggle(cmd.enabled)
        toggle.setToolTip(_("Turn on / pause"))
        toggle.toggled.connect(lambda on: page.repo.update(replace(cmd, enabled=on)))
        edit = icon_button("pencil", _("Edit"), lambda: page.open_dialog(cmd), t.TEXT_2, 17)
        test = soon(icon_button("play", "", None, t.TEXT_2, 17), _("test the command"))

        lay = hbox(left, middle, permission_pill(cmd.permission), 10, toggle, 6, edit, test,
                   spacing=12, margins=(18, 14, 14, 14))
        lay.setStretchFactor(left, 1)
        lay.setStretchFactor(middle, 2)
        self.setLayout(lay)


class BuiltinRow(QFrame):
    def __init__(self, name: str, permission: Permission, info: dict | None = None,
                 enabled: bool = True, on_toggle=None, aliases: list[str] | None = None,
                 on_edit_aliases=None) -> None:
        super().__init__()
        self.setObjectName("row")
        args, desc, tag = {**BUILTIN_INFO, **(info or {})}.get(name, ("", _("Built-in command."), _("System")))
        color = t.TEXT if enabled else t.TEXT_3
        title = hbox(label(f"!{name}", size=16, bold=True, mono=True, color=color), spacing=8)
        if args:
            args_lbl = label(args, color=t.TEXT_3, size=11, mono=True)
            args_lbl.setMinimumWidth(0)  # con la ventana estrecha los argumentos se recortan antes que el nombre
            title.addWidget(args_lbl)
        title.addWidget(Pill(tag, _TAG_COLORS.get(tag, t.TEXT_2), size=10, bold=False))
        title.addStretch(1)
        left = FlexWidth(360, 215)
        left.setLayout(vbox(title, platform_line(frozenset(Platform)), spacing=6))
        state = "" if enabled else _(" · turned off: the bot ignores it")
        alias_text = _("Other names: {0}").format(' '.join(('!' + a for a in aliases))) if aliases else _("No other names")
        meta = clip_label(label(_("{0} · Built into AlpekaBOT{1}").format(alias_text, state), color=t.TEXT_3, size=11, mono=True))
        desc_lbl = ElidedLabel(desc)
        desc_lbl.setStyleSheet(f"font-size: 14px; color: {color};")
        middle = QWidget()
        middle.setLayout(vbox(desc_lbl, meta, spacing=6))
        self.toggle = Toggle(enabled)
        self.toggle.setToolTip(_("Turn this command on or off in chat"))
        if on_toggle is not None:
            self.toggle.toggled.connect(lambda on: on_toggle(name, on))
        self.edit_aliases = icon_button("pencil", _("Edit other names"), lambda: on_edit_aliases(name), t.TEXT_2, 17)
        if on_edit_aliases is None:  # nunca show() sin padre: Windows la abriría como ventana suelta
            self.edit_aliases.hide()
        lay = hbox(left, middle, permission_pill(permission), 10, self.toggle, 6, self.edit_aliases,
                   spacing=12, margins=(18, 14, 14, 14))
        lay.setStretchFactor(left, 1)
        lay.setStretchFactor(middle, 2)
        self.setLayout(lay)


# ====================================================================== página
class CommandsTab(QWidget):
    title = _("Commands (!commands)")
    icon = "terminal"

    def __init__(self, repo: CommandRepository, bus, builtins=None, parent=None, builtin_info=None,
                 builtin_enabled=None, set_builtin_enabled=None, builtin_aliases=None,
                 set_builtin_aliases=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.repo = repo
        self._builtin_aliases = builtin_aliases or (lambda _name: [])
        self._set_builtin_aliases = set_builtin_aliases
        self._builtins = builtins or (lambda: [])
        self._builtin_enabled = builtin_enabled or (lambda _name: True)
        self._set_builtin_enabled = set_builtin_enabled
        self._builtin_info = builtin_info or (lambda: {})  # descripción de comandos con nombre configurable
        self._commands: list[Command] = []

        # ---- acciones de la cabecera
        self._search = SearchBox(_("Search commands…"))
        self._search.setMinimumWidth(120)
        self._search.setMaximumWidth(230)
        self._search.textChanged.connect(self.reload)
        io = soon(icon_button("arrow-up-down", "", None, t.TEXT_2, 17, "iconBox"), _("import / export commands"))
        new = button(_("New command"), "plus", "primary", lambda: self.open_dialog(None))
        self.actions = QWidget()
        self.actions.setLayout(hbox(self._search, io, new, spacing=10))

        # ---- filtros
        self._kind = ChipGroup([(_("All"), "all", None), (_("Custom"), "custom", None),
                                (_("Built-in"), "builtin", None)], stretch=False)
        self._kind.set_value("all")
        self._kind.changed.connect(lambda _d: self.reload())
        self._tw = button("Twitch", object_name="chip")
        self._kk = button("Kick", object_name="chip")
        for b, color in ((self._tw, t.ACCENT), (self._kk, t.KICK)):
            b.setCheckable(True)
            b.setChecked(True)
            b.setIcon(t.icon("radio", color, 12))
            b.toggled.connect(lambda _on: self.reload())
        sep = QFrame()
        sep.setFixedSize(1, 22)
        sep.setStyleSheet(f"background: {t.BORDER};")
        self._stats = StatLine()
        filters = hbox(self._kind, sep, self._tw, self._kk, None, self._stats, spacing=10)

        # ---- listas
        custom_head, self._custom_count = section_header("star", _("Your commands & community"))
        self._custom_list = vbox(spacing=10)
        builtin_head, self._builtin_count = section_header(
            "monitor", _("Built-in commands: music, moderation and more"), color=t.BLUE)
        self._builtin_list = vbox(spacing=10)
        self._empty = label(_("No commands match. Create one with “New command” or in chat with !addcmd !name answer."), color=t.TEXT_3, size=13, wrap=True)
        self._custom_box = QWidget()
        self._custom_pager, self._builtin_pager = Pager(), Pager()
        for pager in (self._custom_pager, self._builtin_pager):
            pager.changed.connect(self.reload)
        self._custom_box.setLayout(vbox(custom_head, self._custom_list, self._empty, self._custom_pager, spacing=10))
        self._builtin_box = QWidget()
        self._builtin_box.setLayout(vbox(builtin_head, self._builtin_list, self._builtin_pager, spacing=10))

        content = vbox(filters, VariablesBar(VARIABLES), 6, self._custom_box, 10, self._builtin_box, None,
                       spacing=14, margins=(28, 20, 28, 24))
        self.setLayout(vbox(scroll_page(content), spacing=0))

        bus.commands_changed.connect(self.reload)
        self.reload()

    def set_compact(self, compact: bool) -> None:
        """Ventana estrecha: el resumen de contadores se oculta para que los filtros quepan."""
        self._stats.setVisible(not compact)

    # ------------------------------------------------------------------ datos
    def _platform_filter(self) -> set[Platform]:
        sel = set()
        if self._tw.isChecked():
            sel.add(Platform.TWITCH)
        if self._kk.isChecked():
            sel.add(Platform.KICK)
        return sel

    def reload(self) -> None:
        self._commands = self.repo.list_all()
        builtins = sorted(self._builtins(), key=lambda b: (b[1], b[0]))
        query = self._search.text().strip().lower().lstrip("!")
        plats = self._platform_filter()
        kind = self._kind.value()

        custom = [c for c in self._commands
                  if (not query or query in c.name.lower() or query in c.response.lower()
                      or any(query in a for a in c.aliases)) and (c.platforms & plats)]
        system = [b for b in builtins
                  if (not query or query in b[0] or any(query in a for a in self._builtin_aliases(b[0]))) and plats]

        active = (sum(1 for c in self._commands if c.enabled)
                  + sum(1 for name, _p in builtins if self._builtin_enabled(name)))
        paused = len(self._commands) + len(builtins) - active
        self._kind.set_text("all", _("All  {0}").format(len(self._commands) + len(builtins)))
        self._kind.set_text("custom", _("Custom  {0}").format(len(self._commands)))
        self._kind.set_text("builtin", _("Built-in  {0}").format(len(builtins)))
        self._stats.set([(t.GREEN, _("{0} On").format(active)), (t.AMBER, _("{0} Paused").format(paused))])
        self._custom_count.setText(f"{len(custom)} comandos")
        self._builtin_count.setText(f"{len(system)} comandos")

        key = (query, frozenset(plats))  # otro filtro = otra lista: se vuelve a la página 1
        clear_layout(self._custom_list)
        for c in self._custom_pager.slice(custom, key):
            self._custom_list.addWidget(CommandRow(self, c))
        clear_layout(self._builtin_list)
        for name, perm in self._builtin_pager.slice(system, key):
            self._builtin_list.addWidget(BuiltinRow(
                name, perm, self._builtin_info(), self._builtin_enabled(name), self._set_builtin_enabled,
                self._builtin_aliases(name), self.open_alias_dialog if self._set_builtin_aliases else None))
        self._empty.setVisible(not custom)
        self._custom_box.setVisible(kind in ("all", "custom"))
        self._builtin_box.setVisible(kind in ("all", "builtin"))

    @property
    def count(self) -> int:
        return len(self._commands)

    def open_dialog(self, cmd: Command | None) -> None:
        # open() y no exec(): exec() crea un bucle anidado que frena las tareas asyncio (qasync)
        dlg = CommandDialog(self.repo, cmd, self)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.open()

    def open_alias_dialog(self, name: str) -> None:
        dlg = AliasDialog(name, self._builtin_aliases(name), self._set_builtin_aliases, self)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.open()


# ======================================================================= modal
class PrefixedLine(QLineEdit):
    """Campo con un prefijo fijo dibujado dentro («!»)."""

    def __init__(self, prefix: str, text: str = "") -> None:
        super().__init__(text)
        self.setObjectName("mono")
        self._prefix = QLabel(prefix, self)
        self._prefix.setStyleSheet(f"color: {t.ACCENT_SOFT}; font-family: '{t.MONO}'; font-weight: 700;")
        self._prefix.move(14, 11)
        self.setTextMargins(16, 0, 0, 0)
        self.setMinimumHeight(40)


class AliasDialog(ModalDialog):
    """Editor de los alias de un comando del sistema (nombres alternativos, p. ej. !cola para !queue)."""

    def __init__(self, name: str, aliases: list[str], save, parent=None) -> None:
        super().__init__(_("Other names for !{0}").format(name), _("Other names the chat can use for this command."),
                         "terminal", parent, width=560)
        self._name = name
        self._save_fn = save
        self._edit = QLineEdit(", ".join(aliases))
        self._edit.setObjectName("mono")
        self._edit.setPlaceholderText("cola, fila")
        self._edit.setMinimumHeight(40)
        self._edit.returnPressed.connect(self._save)
        self.body.addLayout(vbox(self.field_label(_("Other names"), hint=_("separated by commas, no '!'")), self._edit,
                                 spacing=6))
        self._error = label("", color=t.RED, size=12, wrap=True)
        self._error.hide()
        self.body.addWidget(self._error)
        self.footer.addWidget(button(_("Cancel"), slot=self.reject))
        self.footer.addStretch(1)
        self.footer.addWidget(button(_("Save"), "check", "primary", self._save))

    def _save(self) -> None:
        try:
            self._save_fn(self._name, parse_aliases(self._edit.text()))
        except ValueError as exc:
            self._error.setText(str(exc))
            self._error.show()
            return
        self.accept()


class CommandDialog(ModalDialog):
    def __init__(self, repo: CommandRepository, cmd: Command | None, parent=None) -> None:
        super().__init__(
            _("Edit command") if cmd else _("Create new command"),
            _("Choose the answer, who can use it, the platforms and the waiting time."),
            "terminal", parent, width=820,
        )
        self._repo = repo
        self._cmd = cmd
        cmd = cmd or Command(name="", response="")

        # nombre + alias
        self._name = PrefixedLine("!", cmd.name)
        self._name.setPlaceholderText("sorteo")
        self._alias = QLineEdit(", ".join(cmd.aliases))
        self._alias.setObjectName("mono")
        self._alias.setPlaceholderText("giveaway, rifa")
        self._alias.setMinimumHeight(40)
        name_col = vbox(self.field_label(_("Command name"), True, _("no '!' or spaces")), self._name, spacing=6)
        alias_col = vbox(self.field_label(_("Extra names"), hint=_("separated by commas")), self._alias, spacing=6)
        self.body.addLayout(hbox(name_col, alias_col, spacing=16))

        # plataformas
        self._platforms = PlatformPicker(cmd.platforms)
        self.body.addLayout(vbox(self.field_label(_("Active platforms")), self._platforms, spacing=6))

        # permisos
        self._perm = ChipGroup([
            (_("Everyone (public)"), Permission.EVERYONE, "users"),
            (_("Subscribers"), Permission.SUBSCRIBER, "star"),
            ("VIP", Permission.VIP, "gem"),
            (_("Moderators"), Permission.MODERATOR, "shield"),
            (_("Streamer only"), Permission.BROADCASTER, "crown"),
        ])
        self._perm.set_value(cmd.permission)
        self.body.addLayout(vbox(self.field_label(_("Who can use this command?")), self._perm, spacing=6))

        # respuesta
        self._counter = label("", color=t.TEXT_3, size=11, mono=True)
        resp_head = hbox(QLabel(_("<b>Message / bot answer</b> <span style='color:{0}'>*</span>").format(t.ACCENT)),
                         None, self._counter)
        self._response = QPlainTextEdit(cmd.response)
        self._response.setObjectName("mono")
        self._response.setPlaceholderText(_(" joined the giveaway! Good luck 🎉"))
        self._response.setFixedHeight(96)
        self._response.textChanged.connect(self._update_counter)
        insert = VariablesBar(VARIABLES[:9], self._insert, hint="", title=_("Insert:"))
        self.body.addLayout(vbox(resp_head, insert, self._response, spacing=8))

        # cooldowns
        self._cd_slider = QSlider(Qt.Horizontal)
        self._cd_slider.setRange(0, 300)
        self._cd_spin = QSpinBox()
        self._cd_spin.setRange(0, 86_400)
        self._cd_spin.setSuffix("s")
        self._cd_spin.setFixedWidth(84)
        self._cd_spin.setObjectName("mono")
        self._cd_value = label("", color=t.TEXT_3, size=11, mono=True)
        self._cd_slider.valueChanged.connect(self._cd_spin.setValue)
        self._cd_spin.valueChanged.connect(self._on_cooldown)
        self._cd_spin.setValue(cmd.cooldown_s)
        self._on_cooldown(cmd.cooldown_s)
        glob = vbox(hbox(icon_label("clock", t.AMBER), label(_("Waiting time (everyone)"), bold=True), None, self._cd_value),
                    hbox(self._cd_slider, self._cd_spin, spacing=12),
                    label(_("Least time between uses (for everyone, mods too)."), color=t.TEXT_3, size=11),
                    spacing=8)
        user_slider = soon(QSlider(Qt.Horizontal), _("waiting time per person"))
        user_spin = soon(QSpinBox(), _("waiting time per person"))
        user_spin.setFixedWidth(84)
        per_user = vbox(hbox(icon_label("user", t.TEXT_4), label(_("Waiting time per person"), bold=True, color=t.TEXT_3),
                             None, label(_("coming soon"), color=t.TEXT_4, size=11, mono=True)),
                        hbox(user_slider, user_spin, spacing=12),
                        label(_("Stops one person from repeating it again and again."), color=t.TEXT_4, size=11), spacing=8)
        self.body.addWidget(frame("cardInner", hbox(glob, per_user, spacing=28, margins=(18, 14, 18, 14))))

        # opciones
        self._enabled = QCheckBox(_("Command is on"))
        self._enabled.setChecked(cmd.enabled)
        whisper = soon(QCheckBox(_("Whisper only / private message to the user")), _("replies by private message"))
        self.body.addLayout(hbox(self._enabled, 16, whisper, None))

        self._error = label("", color=t.RED, size=12, wrap=True)
        self._error.hide()
        self.body.addWidget(self._error)

        # pie
        if self._cmd:
            self.footer.addWidget(button(_("Delete"), "trash-2", "danger", self._delete, icon_color="#fca5a5"))
        self.footer.addWidget(button(_("Cancel"), slot=self.reject))
        self.footer.addStretch(1)
        self.footer.addWidget(soon(button(_("Test command"), "play", "outlineAccent", icon_color=t.ACCENT_SOFT),
                                   _("test the command")))
        self.footer.addWidget(button(_("Save command"), "check", "primary", self._save))
        self._update_counter()

    def _on_cooldown(self, value: int) -> None:
        self._cd_slider.blockSignals(True)
        self._cd_slider.setValue(min(value, 300))
        self._cd_slider.blockSignals(False)
        self._cd_value.setText(f"{value} seg")

    def _insert(self, var: str) -> None:
        self._response.insertPlainText(var)
        self._response.setFocus()

    def _update_counter(self) -> None:
        n = len(self._response.toPlainText())
        color = t.RED if n > MAX_REPLY_LEN else t.TEXT_3
        self._counter.setText(_("<span style='color:{0}'>{1} / {2} chars</span>").format(color, n, MAX_REPLY_LEN))

    def _save(self) -> None:
        try:
            aliases = tuple(parse_aliases(self._alias.text()))
        except ValueError as exc:
            self._error.setText(str(exc))
            self._error.show()
            return
        data = Command(
            id=self._cmd.id if self._cmd else None,
            aliases=aliases,
            name=self._name.text(),
            response=self._response.toPlainText().replace("\n", " "),
            permission=self._perm.value() if self._perm.value() is not None else Permission.EVERYONE,
            cooldown_s=self._cd_spin.value(),
            platforms=self._platforms.value(),
            enabled=self._enabled.isChecked(),
            use_count=self._cmd.use_count if self._cmd else 0,
        )
        try:
            if self._cmd:
                self._repo.update(data)
            else:
                self._repo.add(data)
        except ValueError as exc:
            self._error.setText(str(exc))
            self._error.show()
            return
        self.accept()

    def _delete(self) -> None:
        answer = QMessageBox.question(self, _("Delete"), _("Delete the command !{0}?").format(self._cmd.name))
        if answer == QMessageBox.Yes:
            self._repo.delete(self._cmd.id)
            self.accept()

