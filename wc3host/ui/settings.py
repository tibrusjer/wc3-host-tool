from __future__ import annotations

import sqlite3
from pathlib import Path
from time import strftime

from PySide6.QtCore import QStandardPaths, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QSpinBox, QVBoxLayout, QWidget)

from .. import __version__, backup, discord, report, system, webui
from ..config import Config
from .widgets import button, hint, no_wheel


class SettingsPage(QWidget):
    changed = Signal()
    maps_changed = Signal()
    discord_test = Signal()
    ratings_changed = Signal()
    app_check = Signal()

    def __init__(self, config: Config, demo: bool = False):
        super().__init__()
        self.config = config
        s = config.settings

        box = QGroupBox("Connection to Warcraft III")
        form = QFormLayout(box)
        self.install_dir = QLineEdit(s.install_dir, readOnly=True)
        form.addRow("Game folder", self._with_button(self.install_dir, self._pick_install))
        self.state = QLabel()
        self.state.setWordWrap(True)
        form.addRow("Link", self.state)
        row = QHBoxLayout()
        self.add = button("Install link", self.install, primary=True)
        self.drop = button("Remove link", self._remove)
        row.addWidget(self.add)
        row.addWidget(self.drop)
        row.addStretch()
        form.addRow("", row)
        form.addRow("", hint(
            "Puts this tool's own page in the game's webui folder and turns on Warcraft III's “Allow "
            "Local Files” setting. The game loads only one such page, so LGNbot and similar tools cannot "
            "connect while the link is installed. Their page is set aside unchanged and returns with "
            "“Remove link”. Restart Warcraft III after either step."))

        box.setEnabled(not demo)  # the demo must not touch the real game

        folders = QGroupBox("Maps")
        form = QFormLayout(folders)
        form.addRow("", self._check("check_maps", "Look online for newer versions of the maps you host"))
        form.addRow("", hint("Reads the public list of open lobbies on wc3stats.com. Nothing about you "
                             "or your maps is sent."))
        self.maps_dir = QLineEdit(s.maps_dir, readOnly=True)
        form.addRow("Maps folder", self._with_button(self.maps_dir, self._pick_maps))

        chat = QGroupBox("Chat commands")
        form = QFormLayout(chat)
        prefix = QLineEdit(s.command_prefix)
        prefix.setMaxLength(2)
        prefix.setMaximumWidth(60)
        prefix.textEdited.connect(lambda t: self._set("command_prefix", t.strip()))
        form.addRow("Prefix", prefix)
        form.addRow("", hint("Avoid “!”: Warcraft III has its own !swap and !kick commands."))
        form.addRow("", self._check("player_commands", "Everyone may use help, stats, teams and status"))

        results = QGroupBox("Results")
        form = QFormLayout(results)
        minutes = QSpinBox(minimum=0, maximum=120, suffix=" min", value=s.min_game_minutes)
        minutes.setMaximumWidth(110)
        no_wheel(minutes)
        minutes.valueChanged.connect(lambda v: self._set("min_game_minutes", v))
        form.addRow("Do not count games shorter than", minutes)
        ratings = self._check("ratings", "Rate players (Elo) and balance teams by rating")
        split = self._check("split_modes", "Separate ratings for each game mode of a map")
        split.setEnabled(s.ratings)
        ratings.toggled.connect(split.setEnabled)
        ratings.toggled.connect(lambda _on: self.ratings_changed.emit())
        form.addRow("", ratings)
        form.addRow("", split)
        form.addRow("", self._check("auto_apply_results", "Apply the suggested winner without asking"))
        form.addRow("", hint("Only use this on maps that end with a proper victory or defeat. Leaving "
                             "early looks like a loss."))

        alerts = QGroupBox("Alerts")
        form = QFormLayout(alerts)
        form.addRow("", self._check("alerts", "Sound and Windows notification when the lobby is full, "
                                              "the game starts or hosting fails"))
        self.discord = QLineEdit(s.discord_url, placeholderText="https://discord.com/api/webhooks/…")
        self.discord.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        self.discord.editingFinished.connect(self._discord_changed)
        row = QHBoxLayout()
        row.addWidget(self.discord)
        row.addWidget(button("Send test", self.discord_test.emit))
        form.addRow("Discord webhook", row)
        self.discord_state = hint("")
        form.addRow("", self.discord_state)
        self._discord_changed()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 12, 9, 9)
        about = QGroupBox("This program")
        form = QFormLayout(about)
        self.version = QLabel(f"Version {__version__}")
        row = QHBoxLayout()
        row.addWidget(self.version, 1)
        row.addWidget(button("Check for a new version", self._check_app))
        form.addRow(row)
        form.addRow(self._check("check_app", "Look on GitHub for a new version when the tool starts"))

        self.open = self._open_url
        row = QHBoxLayout()
        row.addWidget(button("Report a problem", lambda: self.open(report.issue_url()),
                             tip="Opens a new report on GitHub in your browser"))
        row.addWidget(button("Save log without names…", self._save_log))
        row.addWidget(button("Open data folder", self._open_data_folder,
                             tip="Opens the folder containing settings, backups and logs"))
        row.addStretch()
        form.addRow(row)
        form.addRow(hint("Saving the log uses the previous session's log automatically if you just "
                         "restarted. Look through it before you share it."))

        data = QGroupBox("Backup")
        form = QFormLayout(data)
        row = QHBoxLayout()
        row.addWidget(button("Save a backup…", self._save_backup))
        row.addWidget(button("Restore a backup…", self._restore))
        row.addStretch()
        form.addRow(row)
        form.addRow(hint("Settings, bans, admins, notes, ratings and history in one file. Maps are not "
                         "included. Keep the file to yourself: it holds player names, lobby passwords "
                         "and your Discord webhook."))
        data.setEnabled(not demo)

        for group in (box, alerts, chat, results, folders, data, about):
            layout.addWidget(group)
        layout.addStretch()
        self.refresh()

    @staticmethod
    def _with_button(field: QLineEdit, slot) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(field)
        row.addWidget(button("Change…", slot))
        return row

    def _check(self, name: str, label: str) -> QCheckBox:
        w = QCheckBox(label)
        w.setChecked(getattr(self.config.settings, name))
        w.toggled.connect(lambda v: self._set(name, v))
        return w

    def _set(self, name: str, value) -> None:
        setattr(self.config.settings, name, value)
        self.config.save()

    def _check_app(self) -> None:
        self.version.setText(f"Version {__version__}, checking…")
        self.app_check.emit()

    def app_state(self, text: str) -> None:
        self.version.setText(f"Version {__version__}{text}")

    @staticmethod
    def _documents(name: str) -> str:
        place = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        return str(Path(place, name))

    def _open_url(self, url: str) -> None:
        QDesktopServices.openUrl(QUrl(url))

    def _open_data_folder(self) -> None:
        self.open(QUrl.fromLocalFile(str(self.config.path.parent)).toString())

    def _save_log(self) -> None:
        name, _kind = QFileDialog.getSaveFileName(
            self, "Save log without names", self._documents("wc3host-log.txt"), "Text (*.txt)")
        if not name:
            return
        try:
            folder = self.config.path.parent
            log = (folder / "game.log").read_text("utf-8", "replace")
            prev = folder / "game.prev.log"
            if len(log.splitlines()) <= 2 and prev.is_file() and prev.stat().st_size > 0:
                log = prev.read_text("utf-8", "replace")
            Path(name).write_text(report.anonymous(log), "utf-8")
        except OSError as error:
            QMessageBox.warning(self, "Save log", f"The log was not saved.\n\n{error}")

    def _save_backup(self) -> None:
        name, _kind = QFileDialog.getSaveFileName(
            self, "Save a backup", self._documents(f"WC3HostTool backup {strftime('%Y-%m-%d')}.zip"),
            "Backup (*.zip)")
        if not name:
            return
        try:
            self.config.save()
            backup.save(self.config.path.parent, Path(name))
        except (OSError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Save a backup", f"The backup was not saved.\n\n{error}")
        else:
            QMessageBox.information(self, "Save a backup", "The backup is saved.")

    def _restore(self) -> None:
        name, _kind = QFileDialog.getOpenFileName(
            self, "Restore a backup", self._documents(""), "Backup (*.zip)")
        if not name:
            return
        try:
            backup.prepare(Path(name), self.config.path.parent)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Restore a backup", str(error))
        else:
            QMessageBox.information(
                self, "Restore a backup", "Close the tool and start it again to restore the backup. It "
                "replaces your current settings, bans, notes and history, which are saved first.")

    def _discord_changed(self) -> None:
        url = self.discord.text().strip()
        if url != self.config.settings.discord_url:
            self._set("discord_url", url)
        self.discord_state.setText(
            "That is not a Discord webhook address, so nothing is sent." if url and not discord.valid(url)
            else "Posts when a public lobby opens and when one slot is left: lobby name, map and "
                 "player count, no player names. Empty: nothing is sent.")

    def discord_test_result(self, _ok: bool, message: str) -> None:
        self.discord_state.setText(message)

    def linked(self) -> bool:
        folder = self.config.settings.install_dir
        return bool(folder) and webui.is_installed(folder) and system.local_files_allowed()

    def refresh(self) -> None:
        linked = self.linked()
        folder = self.config.settings.install_dir
        other = bool(folder) and webui.other_page(folder)
        self.state.setText("Installed" if linked else
                           "Not installed. Another tool's page is active." if other else "Not installed")
        self.add.setEnabled(bool(self.config.settings.install_dir) and not linked)
        self.drop.setEnabled(linked)

    def install(self) -> None:
        folder = self.config.settings.install_dir
        if not folder:
            self._pick_install()
            folder = self.config.settings.install_dir
            if not folder:
                return
        installed = False
        try:
            webui.install(folder)
            installed = True
            system.allow_local_files()
        except (OSError, ValueError) as error:
            if installed:
                try:
                    webui.uninstall(folder)
                except OSError:
                    pass
            QMessageBox.warning(self, "Install link", f"The link was not installed.\n\n{error}")
        else:
            QMessageBox.information(self, "Install link",
                                    "Installed. Restart Warcraft III if it is running.")
        self.refresh()
        self.changed.emit()

    def _remove(self) -> None:
        try:
            webui.uninstall(self.config.settings.install_dir)
        except OSError as error:
            QMessageBox.warning(self, "Remove link", str(error))
        self.refresh()
        self.changed.emit()

    def _pick_install(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Warcraft III folder", self.install_dir.text())
        if not folder:
            return
        if not Path(folder, "_retail_").is_dir():
            QMessageBox.warning(self, "Warcraft III folder",
                                "Choose the folder that contains “_retail_”.")
            return
        self._set("install_dir", str(Path(folder)))
        self.install_dir.setText(str(Path(folder)))
        self.refresh()
        self.changed.emit()

    def _pick_maps(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Maps folder", self.maps_dir.text())
        if folder:
            self._set("maps_dir", str(Path(folder)))
            self.maps_dir.setText(str(Path(folder)))
            self.maps_changed.emit()
