"""Pestaña «Moderación»: ajustes de los filtros, palabras prohibidas e historial de acciones."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.models import Permission
from ..features.moderation import ModAction, ModerationService, format_escalation, parse_escalation
from ..i18n import _
from . import theme as t
from .pager import Pager
from .widgets import button, fill as _fill, hbox, table as _table

_EXEMPT_LEVELS = (Permission.SUBSCRIBER, Permission.VIP, Permission.MODERATOR)
_GRAY = "#8A8A93"


def _local_time(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%d/%m %H:%M")
    except ValueError:
        return iso


def _exempt_combo(value: int) -> QComboBox:
    combo = QComboBox()
    for p in _EXEMPT_LEVELS:
        label = f"{p.label} o superior" if p < Permission.MODERATOR else _("Only moderators and the streamer")
        combo.addItem(label, int(p))
    idx = combo.findData(value)
    combo.setCurrentIndex(idx if idx >= 0 else len(_EXEMPT_LEVELS) - 1)
    return combo


class ModerationTab(QWidget):
    title = _("Moderation & filters")
    icon = "shield"

    def __init__(self, service: ModerationService, bus, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.actions = None
        self._svc = service
        self._words = []
        self._actions: list[ModAction] = []

        tabs = QTabWidget()
        tabs.addTab(self._build_filters(), _("Filters"))
        tabs.addTab(self._build_words(), _("Banned words"))
        tabs.addTab(self._build_history(), _("History"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 20, 28, 20)
        lay.addWidget(tabs)

        bus.banned_words_changed.connect(self._reload_words)
        bus.mod_actions_changed.connect(self._reload_history)
        self._reload_words()
        self._reload_history()

    # --------------------------------------------------------------- filtros
    def _build_filters(self) -> QWidget:
        cfg = self._svc.config

        self._enabled = QCheckBox(_("Automatic filters are on"))
        self._enabled.setChecked(cfg.enabled)
        self._announce = QCheckBox(_("Tell the chat about each automatic penalty"))
        self._announce.setChecked(cfg.announce)
        self._escalation = QLineEdit(format_escalation(self._svc.steps))
        self._escalation.setToolTip(
            _("What happens on the 1st, 2nd, 3rd… break, separated by commas.\nwarn = delete the message and warn · 60, 10m, 1h = mute for that long · ban = blocked for good.\nAfter the last step, the last one repeats.")
        )
        self._escalation.editingFinished.connect(self._save_escalation)
        self._escalation_msg = QLabel(
            _("<span style='color:{0}'>warn = delete + warn · 60, 10m, 1h = mute · ban</span>").format(_GRAY)
        )
        self._reset = QSpinBox()
        self._reset.setRange(1, 10_080)
        self._reset.setSuffix(" min")
        self._reset.setValue(cfg.strike_reset_min)

        general = QGroupBox(_("General"))
        form = QFormLayout(general)
        form.addRow(self._enabled)
        form.addRow(self._announce)
        form.addRow(_("Steps:"), self._escalation)
        form.addRow("", self._escalation_msg)
        form.addRow(_("Forget broken rules after:"), self._reset)
        note = QLabel(
            _("<span style='color:{0}'>Broken rules are counted for each person and platform, adding up all filters. Moderators and the streamer are never filtered.</span>").format(_GRAY)
        )
        note.setWordWrap(True)
        form.addRow(note)

        self._links = QCheckBox(_("Delete links"))
        self._links.setChecked(cfg.links_enabled)
        self._links_exempt = _exempt_combo(cfg.links_exempt)
        self._whitelist = QPlainTextEdit("\n".join(cfg.links_whitelist))
        self._whitelist.setPlaceholderText(_("One website per line, e.g. youtube.com"))
        self._whitelist.setMaximumHeight(110)
        save_wl = button(_("Save allowed list"), "check")
        save_wl.clicked.connect(self._save_whitelist)
        self._permit = QSpinBox()
        self._permit.setRange(5, 3600)
        self._permit.setSuffix(" s")
        self._permit.setValue(cfg.permit_s)

        links = QGroupBox(_("Links"))
        lform = QFormLayout(links)
        lform.addRow(self._links)
        lform.addRow(_("Who can post links:"), self._links_exempt)
        lform.addRow(_("Allowed websites:"), self._whitelist)
        lform.addRow("", save_wl)
        lform.addRow(_("!permit time:"), self._permit)
        lnote = QLabel(
            _("<span style='color:{0}'>Other pages of the same website also count (www.youtube.com, m.youtube.com). <b>!permit user</b> lets them send just one link.</span>").format(_GRAY)
        )
        lnote.setWordWrap(True)
        lform.addRow(lnote)

        self._words_on = QCheckBox(_("Delete messages with banned words"))
        self._words_on.setChecked(cfg.words_enabled)
        self._words_exempt = _exempt_combo(cfg.words_exempt)
        words = QGroupBox(_("Banned words"))
        wform = QFormLayout(words)
        wform.addRow(self._words_on)
        wform.addRow(_("Not affected:"), self._words_exempt)

        for chk in (self._enabled, self._announce, self._links, self._words_on):
            chk.toggled.connect(self._save)
        for spin in (self._reset, self._permit):
            spin.valueChanged.connect(self._save)
        for combo in (self._links_exempt, self._words_exempt):
            combo.currentIndexChanged.connect(self._save)

        commands = QLabel(
            _("<span style='color:{0}'>Commands for mods (Twitch and Kick): <b>!timeout user [600 | 10m | 1h] [reason]</b>, <b>!ban user [reason]</b>, <b>!unban user</b>, <b>!permit user</b>. You can also right-click someone's name in the chat.</span>").format(_GRAY)
        )
        commands.setWordWrap(True)

        inner = QWidget()
        lay = QVBoxLayout(inner)
        for w in (general, links, words, commands):
            lay.addWidget(w)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        return scroll

    def _save(self) -> None:
        cfg = self._svc.config
        cfg.enabled = self._enabled.isChecked()
        cfg.announce = self._announce.isChecked()
        cfg.strike_reset_min = self._reset.value()
        cfg.links_enabled = self._links.isChecked()
        cfg.links_exempt = self._links_exempt.currentData()
        cfg.permit_s = self._permit.value()
        cfg.words_enabled = self._words_on.isChecked()
        cfg.words_exempt = self._words_exempt.currentData()
        self._svc.save()

    def _save_escalation(self) -> None:
        try:
            steps = parse_escalation(self._escalation.text())
        except ValueError as exc:
            self._escalation_msg.setText(f"<span style='color:#F85149'>{exc}</span>")
            return
        self._svc.config.escalation = steps
        self._svc.save()
        self._escalation.setText(format_escalation(steps))
        self._escalation_msg.setText(_("<span style='color:#3FB950'>Saved</span>"))

    def _save_whitelist(self) -> None:
        domains = []
        for line in self._whitelist.toPlainText().splitlines():
            d = line.strip().lower()
            if d and d not in domains:
                domains.append(d)
        self._svc.config.links_whitelist = domains
        self._svc.save()
        self._whitelist.setPlainText("\n".join(domains))

    # ------------------------------------------------------------- palabras
    def _build_words(self) -> QWidget:
        self._word_input = QLineEdit()
        self._word_input.setPlaceholderText(_("Banned word or phrase"))
        self._word_input.returnPressed.connect(self._add_word)
        self._word_regex = QCheckBox(_("Pattern (advanced)"))
        add = button(_("Add"), "plus", "primary")
        add.clicked.connect(self._add_word)
        row = QHBoxLayout()
        row.addWidget(self._word_input, 1)
        row.addWidget(self._word_regex)
        row.addWidget(add)
        self._word_msg = QLabel()
        self._word_table = _table([_("Word"), _("Type")], 0)
        self._word_pager = Pager()
        self._word_pager.changed.connect(self._reload_words)
        info = QLabel(
            _("<span style='color:{0}'>The whole word (and its plural) is searched, ignoring capital letters and accents, and it catches tricks like “puuuta”, “p.u.t.a” or “pvt4”; “computadora” does not trigger. Patterns are applied to the text in lowercase and without accents.</span>").format(_GRAY)
        )
        info.setWordWrap(True)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addLayout(row)
        lay.addWidget(self._word_msg)
        lay.addWidget(self._word_table, 1)
        lay.addWidget(self._word_pager)
        lay.addLayout(hbox(button(_("Remove"), "trash-2", slot=self._remove_word), None))
        lay.addWidget(info)
        return w

    def _add_word(self) -> None:
        try:
            self._svc.repo.word_add(self._word_input.text(), self._word_regex.isChecked())
        except ValueError as exc:
            self._word_msg.setText(f"<span style='color:#F85149'>{exc}</span>")
            return
        self._word_input.clear()
        self._word_msg.clear()

    def _remove_word(self) -> None:
        r = self._word_table.currentRow()
        if 0 <= r < len(self._words):
            self._svc.repo.word_remove(self._words[r].id)

    def _reload_words(self) -> None:
        self._words = self._word_pager.slice(self._svc.repo.words_list())  # solo la página visible: _remove_word usa la fila
        _fill(self._word_table, [[w.pattern, _("Pattern") if w.is_regex else _("Word")] for w in self._words])

    # ------------------------------------------------------------ historial
    def _build_history(self) -> QWidget:
        self._history = _table([_("Date"), _("Platform"), _("User"), _("Action"), _("Reason"), _("By"), _("Message")], 6)
        self._history_pager = Pager()
        self._history_pager.changed.connect(self._reload_history)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addLayout(hbox(button(_("Clear history"), "trash-2", "danger", self._clear_history, icon_color="#fca5a5"), None))
        lay.addWidget(self._history, 1)
        lay.addWidget(self._history_pager)
        lay.addWidget(QLabel(_("<span style='color:{0}'>The 500 most recent actions are shown.</span>").format(_GRAY)))
        return w

    def _reload_history(self) -> None:
        self._actions = self._history_pager.slice(self._svc.repo.recent_actions())
        _fill(self._history, [
            [_local_time(a.created_at), a.platform.label, a.user_name, a.label, a.reason,
             f"{a.moderator} (auto)" if a.source == "auto" else a.moderator, a.message]
            for a in self._actions
        ])

    def _clear_history(self) -> None:
        answer = QMessageBox.question(self, _("Clear history"), _("Clear all the moderation history?"))
        if answer == QMessageBox.Yes:
            self._svc.repo.clear_actions()
