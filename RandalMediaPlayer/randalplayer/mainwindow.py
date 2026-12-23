"""Main window: menus, control bar, playlist panel, hotkeys and screen modes."""
import ctypes
import os
import sys
import time

from PyQt6.QtCore import QEvent, QTimer, Qt
from PyQt6.QtGui import QAction, QActionGroup, QCursor, QKeySequence
from PyQt6.QtWidgets import (QApplication, QDockWidget, QFileDialog, QHBoxLayout, QInputDialog,
                             QLabel, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QSlider,
                             QToolButton, QVBoxLayout, QWidget)

from . import APP_NAME, CREDIT, __version__, media
from .dialogs import EffectsDialog
from .engine import ENDED, ERROR, IDLE, MAX_VOLUME, OPENING, PAUSED, PLAYING, Snapshot
from .playlist import (REPEAT_ALL, REPEAT_MODES, REPEAT_OFF, REPEAT_ONE, Item, Playlist,
                       is_hls_manifest, load_m3u, save_m3u)
from .widgets import PlaylistView, SeekBar, VideoFrame

SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0)
ASPECTS = (("Fit (original)", "fit"), ("16:9", "16:9"), ("4:3", "4:3"), ("Crop to fill", "crop"))
HIDE_AFTER = 2.0  # seconds of mouse inactivity in fullscreen
SHORTCUT_HELP = """Space: play / pause      S: stop      E: next frame
Left / Right: seek 5 s      Shift + arrows: 10 s      Ctrl + arrows: 60 s
Up / Down: volume      M: mute
F or double-click: fullscreen      Esc: leave fullscreen / mini player
N / P: next / previous      R: shuffle      L: repeat mode
[ / ]: slower / faster      =: normal speed
V: next subtitle track      B: next audio track      A: aspect ratio
G / H: subtitles 50 ms earlier / later      J: reset subtitle delay
Ctrl+O: open file      Ctrl+F: open folder      Ctrl+N: network stream
Ctrl+T: jump to time      Ctrl+L: playlist      Ctrl+E: effects
Ctrl+H: mini player      Ctrl+Shift+T: always on top
Ctrl+U: load subtitle      Ctrl+I / Ctrl+S: import / export playlist      Ctrl+Q: quit"""


class MainWindow(QMainWindow):
    def __init__(self, engine, settings):
        super().__init__()
        self.engine, self.settings = engine, settings
        self.playlist = Playlist()
        self.playing_item = None   # item loaded in the engine
        self.snapshot = Snapshot()
        self.effects = None
        self.mini = False
        self._before_mini = None
        self._before_full = None
        self._failures = 0
        self._meta_due = 0.0
        self._last_mouse = QCursor.pos()
        self._last_activity = time.monotonic()
        self._cursor_hidden = False
        self._awake = False
        self.eq_state = {"enabled": False, "preamp": 0.0, "gains": [0.0] * 10}

        self.setWindowTitle(f"{APP_NAME} - {CREDIT}")
        self.resize(1024, 640)
        self.setAcceptDrops(True)
        self._build_ui()
        self._build_menus()
        self._restore_settings()
        self.engine.attach(int(self.video.winId()))

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(100)

    # ================= construction ====================================
    def _button(self, text, tip, slot, checkable=False):
        button = QToolButton()
        button.setText(text)
        button.setToolTip(tip)
        button.setCheckable(checkable)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Space stays play/pause
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _build_ui(self):
        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.video = VideoFrame()
        self.video.doubleClicked.connect(self.toggle_fullscreen)
        self.video.menuRequested.connect(self._context_menu)
        self.video.scrolled.connect(lambda d: self.change_volume(5 * d))
        self.video.resized.connect(self._refresh_crop)
        outer.addWidget(self.video, 1)

        self.controls = QWidget()
        bar = QVBoxLayout(self.controls)
        bar.setContentsMargins(8, 4, 8, 4)
        bar.setSpacing(2)
        seek_row = QHBoxLayout()
        self.time_label, self.length_label = QLabel("00:00"), QLabel("00:00")
        self.seekbar = SeekBar()
        self.seekbar.seekRequested.connect(self.seek_to)
        seek_row.addWidget(self.time_label)
        seek_row.addWidget(self.seekbar, 1)
        seek_row.addWidget(self.length_label)
        bar.addLayout(seek_row)

        row = QHBoxLayout()
        row.setSpacing(2)
        self.play_button = self._button("▶", "Play / Pause (Space)", self.toggle_play)
        self.stop_button = self._button("■", "Stop (S)", self.stop)
        self.prev_button = self._button("|◀", "Previous (P)", lambda: self.step(-1))
        self.next_button = self._button("▶|", "Next (N)", lambda: self.step(1))
        self.frame_button = self._button("Step", "Next frame (E)", self.frame_step)
        self.shuffle_button = self._button("Shuffle", "Shuffle (R)", self.toggle_shuffle, True)
        self.repeat_button = self._button("Repeat: off", "Repeat mode (L)", self.cycle_repeat, True)
        self.playlist_button = self._button("Playlist", "Show playlist (Ctrl+L)", self.toggle_playlist, True)
        self.full_button = self._button("Full", "Fullscreen (F)", self.toggle_fullscreen)
        self.mini_button = self._button("Mini", "Mini player, always on top (Ctrl+H)", self.toggle_mini, True)
        for button in (self.play_button, self.stop_button, self.prev_button, self.next_button,
                       self.frame_button, self.shuffle_button, self.repeat_button):
            row.addWidget(button)
        self.status = QLabel("")
        self.status.setMinimumWidth(1)  # long messages never widen the window
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.status, 1)  # takes all the spare room
        self.speed_button = self._button("1.00x", "Playback speed (click for normal)",
                                         lambda: self.set_rate(1.0))
        row.addWidget(self.speed_button)
        self.mute_button = self._button("Vol", "Mute (M)", self.toggle_mute, True)
        row.addWidget(self.mute_button)
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, MAX_VOLUME)
        self.volume_slider.setFixedWidth(110)
        self.volume_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume_slider.valueChanged.connect(self.set_volume)
        self.volume_label = QLabel("100%")
        self.volume_label.setMinimumWidth(40)
        row.addWidget(self.volume_slider)
        row.addWidget(self.volume_label)
        for button in (self.playlist_button, self.mini_button, self.full_button):
            row.addWidget(button)
        bar.addLayout(row)
        self.credit_label = QLabel(CREDIT)
        self.credit_label.setObjectName("credit")
        self.credit_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        bar.addWidget(self.credit_label)
        outer.addWidget(self.controls)
        self.setCentralWidget(central)

        self.list = PlaylistView()
        self.list.itemDoubleClicked.connect(self._list_activated)
        self.list.itemActivated.connect(self._list_activated)
        self.list.filesDropped.connect(self._dropped_on_list)
        self.list.orderChanged.connect(self._sync_order)
        self.list.removeRequested.connect(self.remove_selected)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.list)
        buttons = QHBoxLayout()
        for text, tip, slot in (("Add", "Add files", self.add_files_dialog),
                                ("Remove", "Remove selected (Del)", self.remove_selected),
                                ("Clear", "Clear playlist", self.clear_playlist),
                                ("Save", "Export M3U", self.export_dialog)):
            buttons.addWidget(self._button(text, tip, slot))
        layout.addLayout(buttons)
        self.dock = QDockWidget("Playlist", self)
        self.dock.setWidget(panel)
        self.dock.setMinimumWidth(240)
        self.dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.dock.hide()
        self.dock.visibilityChanged.connect(
            lambda _: self.playlist_button.setChecked(not self.dock.isHidden()))

    def _action(self, menu, text, slot, *keys, checkable=False):
        action = QAction(text, self)
        action.setCheckable(checkable)
        if keys:
            action.setShortcuts([QKeySequence(k) for k in keys])
        action.triggered.connect(lambda _checked=False: slot())
        menu.addAction(action)
        self.addAction(action)  # shortcuts keep working when the menu bar is hidden
        return action

    def _build_menus(self):
        bar = self.menuBar()
        m = bar.addMenu("&Media")
        self._action(m, "Open File...", self.open_files_dialog, "Ctrl+O")
        self._action(m, "Open Folder...", self.open_folder_dialog, "Ctrl+F")
        self._action(m, "Open Network Stream...", self.open_url_dialog, "Ctrl+N")
        self._action(m, "Add to Playlist...", self.add_files_dialog, "Ctrl+Shift+O")
        m.addSeparator()
        self._action(m, "Import Playlist (M3U)...", self.import_dialog, "Ctrl+I")
        self._action(m, "Export Playlist (M3U)...", self.export_dialog, "Ctrl+S")
        m.addSeparator()
        self._action(m, "Quit", self.close, "Ctrl+Q")

        m = bar.addMenu("&Playback")
        self._action(m, "Play / Pause", self.toggle_play, "Space", "Media Play", "Media Pause")
        self._action(m, "Stop", self.stop, "S", "Media Stop")
        self._action(m, "Previous", lambda: self.step(-1), "P", "Media Previous")
        self._action(m, "Next", lambda: self.step(1), "N", "Media Next")
        self._action(m, "Next Frame", self.frame_step, "E")
        m.addSeparator()
        for text, seconds, key in (("Back 5 s", -5, "Left"), ("Forward 5 s", 5, "Right"),
                                   ("Back 10 s", -10, "Shift+Left"), ("Forward 10 s", 10, "Shift+Right"),
                                   ("Back 1 min", -60, "Ctrl+Left"), ("Forward 1 min", 60, "Ctrl+Right")):
            self._action(m, text, lambda s=seconds: self.seek_by(s * 1000), key)
        self._action(m, "Jump to Time...", self.jump_dialog, "Ctrl+T")
        m.addSeparator()
        speed = m.addMenu("Speed")
        self.speed_group = QActionGroup(self)
        self.speed_actions = {}
        for value in SPEEDS:
            action = self._action(speed, f"{value:g}x", lambda v=value: self.set_rate(v), checkable=True)
            self.speed_group.addAction(action)
            self.speed_actions[value] = action
        self.speed_group.setExclusionPolicy(QActionGroup.ExclusionPolicy.ExclusiveOptional)
        self._action(m, "Slower", lambda: self.nudge_rate(-1), "[", "-")
        self._action(m, "Faster", lambda: self.nudge_rate(1), "]", "+")
        self._action(m, "Normal Speed", lambda: self.set_rate(1.0), "=")
        m.addSeparator()
        self.shuffle_action = self._action(m, "Shuffle", self.toggle_shuffle, "R", checkable=True)
        repeat = m.addMenu("Repeat")
        group = QActionGroup(self)
        self.repeat_actions = {}
        for mode, text in ((REPEAT_OFF, "Off"), (REPEAT_ALL, "All"), (REPEAT_ONE, "One")):
            action = self._action(repeat, text, lambda v=mode: self.set_repeat(v), checkable=True)
            group.addAction(action)
            self.repeat_actions[mode] = action
        self._action(m, "Cycle Repeat Mode", self.cycle_repeat, "L")

        m = bar.addMenu("&Audio")
        self.audio_menu = m.addMenu("Audio Track")
        self.audio_menu.aboutToShow.connect(lambda: self._fill_tracks(self.audio_menu, "audio"))
        self._action(m, "Next Audio Track", lambda: self.cycle_track("audio"), "B")
        m.addSeparator()
        self._action(m, "Volume Up", lambda: self.change_volume(5), "Up", "Ctrl+Up")
        self._action(m, "Volume Down", lambda: self.change_volume(-5), "Down", "Ctrl+Down")
        self.mute_action = self._action(m, "Mute", self.toggle_mute, "M", checkable=True)
        m.addSeparator()
        self._action(m, "Equalizer...", lambda: self.show_effects(0))

        m = bar.addMenu("&Video")
        aspect = m.addMenu("Aspect Ratio")
        group = QActionGroup(self)
        self.aspect_actions = {}
        for text, key in ASPECTS:
            action = self._action(aspect, text, lambda v=key: self.set_aspect(v), checkable=True)
            group.addAction(action)
            self.aspect_actions[key] = action
        self.aspect_mode = "fit"
        self.aspect_actions["fit"].setChecked(True)
        self._action(m, "Next Aspect Ratio", self.cycle_aspect, "A")
        self._action(m, "Fullscreen", self.toggle_fullscreen, "F", "F11")
        self._action(m, "Leave Fullscreen / Mini Player", self.escape, "Esc")
        m.addSeparator()
        self._action(m, "Video Adjustments...", lambda: self.show_effects(1))

        m = bar.addMenu("&Subtitle")
        self._action(m, "Load Subtitle File...", self.subtitle_dialog, "Ctrl+U")
        self.sub_menu = m.addMenu("Subtitle Track")
        self.sub_menu.aboutToShow.connect(lambda: self._fill_tracks(self.sub_menu, "subtitle"))
        self._action(m, "Next Subtitle Track", lambda: self.cycle_track("subtitle"), "V")
        m.addSeparator()
        self._action(m, "Delay -50 ms (show earlier)", lambda: self.nudge_delay(-50), "G")
        self._action(m, "Delay +50 ms (show later)", lambda: self.nudge_delay(50), "H")
        self._action(m, "Set Delay...", self.delay_dialog)
        self._action(m, "Reset Delay", lambda: self.set_delay(0), "J")

        m = bar.addMenu("&Tools")
        self._action(m, "Effects and Filters...", lambda: self.show_effects(0), "Ctrl+E")
        self.playlist_action = self._action(m, "Show / Hide Playlist", self.toggle_playlist, "Ctrl+L")
        self.top_action = self._action(m, "Always on Top", self.apply_on_top, "Ctrl+Shift+T", checkable=True)
        self.mini_action = self._action(m, "Mini Player", self.toggle_mini, "Ctrl+H", checkable=True)
        self.hw_action = self._action(m, "Hardware Acceleration", self.toggle_hardware, checkable=True)
        m.addSeparator()
        self._action(m, "Keyboard Shortcuts", lambda: QMessageBox.information(
            self, "Keyboard Shortcuts", SHORTCUT_HELP), "F1")
        self._action(m, "About", self.about)

    # ================= settings ========================================
    def _restore_settings(self):
        s = self.settings
        self.volume_slider.setValue(s.value("volume", 100, int))
        self.set_volume(self.volume_slider.value())
        repeat = s.value("repeat", REPEAT_OFF, str)
        self.set_repeat(repeat if repeat in REPEAT_MODES else REPEAT_OFF)
        self.set_shuffle(s.value("shuffle", False, bool))
        self.hw_action.setChecked(self.engine.hardware)
        try:
            gains = [float(v) for v in s.value("eq_gains", "", str).split(",") if v]
            if len(gains) == 10:
                self.eq_state = {"enabled": s.value("eq_enabled", False, bool),
                                 "preamp": s.value("eq_preamp", 0.0, float), "gains": gains}
        except (ValueError, TypeError):
            pass
        if self.eq_state["enabled"]:
            self.engine.set_equalizer(self.eq_state["preamp"], self.eq_state["gains"])
        geometry = s.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
            if self.isFullScreen():
                self.setWindowState(Qt.WindowState.WindowNoState)

    def _save_settings(self):
        if self.mini:
            self.toggle_mini()
        if self.isFullScreen():
            self.toggle_fullscreen()
        s = self.settings
        s.setValue("volume", self.engine.volume)
        s.setValue("repeat", self.playlist.repeat)
        s.setValue("shuffle", self.playlist.shuffle)
        s.setValue("hardware", self.engine.hardware)
        s.setValue("eq_enabled", self.eq_state["enabled"])
        s.setValue("eq_preamp", self.eq_state["preamp"])
        s.setValue("eq_gains", ",".join(str(v) for v in self.eq_state["gains"]))
        s.setValue("geometry", self.saveGeometry())
        s.sync()

    def closeEvent(self, event):
        self.timer.stop()
        self._save_settings()
        self._show_cursor()
        self._keep_awake(False)
        self.engine.stop()
        if self.effects:
            self.effects.close()
        super().closeEvent(event)

    def flash(self, text):
        """Short message in the control bar."""
        self.status.setText(text)
        self.status.setToolTip(text)
        QTimer.singleShot(3000, lambda t=text: self.status.text() == t and self.status.setText(""))

    # ================= opening media ===================================
    def collect_items(self, sources):
        """Turn files, folders, playlists and URLs into items; subtitles are returned apart."""
        items, subtitles, problems = [], [], []
        for source in sources:
            source = source.strip()
            if not source:
                continue
            if source.lower().startswith("file:"):
                source = media.file_uri_to_path(source)
            if media.is_url(source):
                items.append(Item(source))
                continue
            path = os.path.abspath(os.path.expanduser(source))
            ext = media.extension(path)
            if os.path.isdir(path):
                items.extend(Item(p) for p in media.scan_folder(path))
            elif not os.path.isfile(path):
                problems.append(f"Not found: {path}")
            elif ext in media.PLAYLIST_EXT and not is_hls_manifest(path):
                try:
                    items.extend(load_m3u(path))
                except (OSError, UnicodeError) as error:
                    problems.append(f"{os.path.basename(path)}: {error}")
            elif ext in media.SUBTITLE_EXT:
                subtitles.append(path)
            else:
                items.append(Item(path))
        return items, subtitles, problems

    def open_sources(self, sources, play=False, replace=False, position=None):
        items, subtitles, problems = self.collect_items(sources)
        if items:
            if replace:
                self.clear_playlist()
            self.playlist.add(items, position)
            self._rebuild_list()
            if play:
                self._failures = 0
                first = items[0]
                if self.playlist.shuffle and len(items) > 1:
                    first = self.playlist._rng.choice(items)
                self.play_item(first)
            else:
                self.flash(f"Added {len(items)} item(s)")
        for path in subtitles:
            self.load_subtitle(path)
        if problems:
            self.flash(problems[0])
        elif not items and not subtitles:
            self.flash("No playable media found")
        return items

    def play_item(self, item):
        self.playlist.select(item)
        if not media.is_url(item.source) and not os.path.isfile(item.source):
            self._handle_failure(f"File not found: {item.title}")
            return
        self.playing_item = item
        self.engine.load(item.source)
        for path in item.subtitles:  # restore after replay, repeat or reload
            if os.path.isfile(path):
                self.engine.add_subtitle(path)
        self.engine.set_sub_delay(item.sub_delay)
        self._meta_due = time.monotonic() + 0.8
        self._mark_current()
        self.setWindowTitle(f"{item.title} - {APP_NAME} - {CREDIT}")

    def open_files_dialog(self):
        files = self._ask_files("Open media")
        if files:
            self.open_sources(files, play=True, replace=True)

    def add_files_dialog(self):
        files = self._ask_files("Add to playlist")
        if files:
            self.open_sources(files, play=self.playing_item is None)

    def _ask_files(self, title):
        patterns = " ".join(f"*{e}" for e in sorted(media.MEDIA_EXT | media.PLAYLIST_EXT))
        files, _ = QFileDialog.getOpenFileNames(
            self, title, self.settings.value("last_dir", "", str),
            f"Media files ({patterns});;All files (*)")
        if files:
            self.settings.setValue("last_dir", os.path.dirname(files[0]))
        return files

    def open_folder_dialog(self):
        folder = QFileDialog.getExistingDirectory(self, "Open folder",
                                                  self.settings.value("last_dir", "", str))
        if folder:
            self.settings.setValue("last_dir", folder)
            self.open_sources([folder], play=True, replace=True)

    def open_url_dialog(self):
        clip = QApplication.clipboard().text().strip()
        text, ok = QInputDialog.getText(self, "Open Network Stream",
                                        "URL (http, https, HLS .m3u8, rtsp, rtmp, udp):",
                                        text=clip if media.is_url(clip) else "")
        if ok:
            self.open_url(text)

    def open_url(self, text):
        text = text.strip()
        if not media.is_url(text):
            self.flash("That is not a supported network URL")
            return False
        self.open_sources([text], play=True)
        return True

    def import_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import playlist",
                                              self.settings.value("last_dir", "", str),
                                              "Playlists (*.m3u *.m3u8);;All files (*)")
        if path:
            self.import_playlist(path)

    def import_playlist(self, path):
        try:
            items = load_m3u(path)
        except (OSError, UnicodeError) as error:
            self.flash(f"Could not read playlist: {error}")
            return 0
        self.playlist.add(items)
        self._rebuild_list()
        self.dock.show()
        self.flash(f"Imported {len(items)} item(s)")
        return len(items)

    def export_dialog(self):
        if not self.playlist.items:
            self.flash("The playlist is empty")
            return
        path, chosen = QFileDialog.getSaveFileName(
            self, "Export playlist", os.path.join(self.settings.value("last_dir", "", str), "playlist.m3u8"),
            "M3U8 playlist (*.m3u8);;M3U playlist (*.m3u)")
        if path:
            if media.extension(path) not in media.PLAYLIST_EXT:
                path += ".m3u" if "*.m3u)" in chosen else ".m3u8"
            self.export_playlist(path)

    def export_playlist(self, path):
        try:
            save_m3u(path, self.playlist.items)
        except (OSError, UnicodeError) as error:
            self.flash(f"Could not save playlist: {error}")
            return False
        self.flash("Playlist saved")
        return True

    # ----- drag and drop --------------------------------------------------
    @staticmethod
    def _url_sources(urls):
        return [u.toLocalFile() if u.isLocalFile() else u.toString() for u in urls]

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        sources = self._url_sources(event.mimeData().urls())
        if sources:
            event.acceptProposedAction()
            self.open_sources(sources, play=True)

    def _dropped_on_list(self, urls, row):
        self.open_sources(self._url_sources(urls), play=self.playing_item is None, position=row)

    # ================= playlist view ===================================
    def _label(self, item):
        time_text = f"   [{media.format_time(item.duration)}]" if item.duration else ""
        return f"{item.title}{time_text}"

    def _rebuild_list(self):
        self.list.clear()
        for item in self.playlist.items:
            row = QListWidgetItem(self._label(item))
            row.setData(Qt.ItemDataRole.UserRole, id(item))
            row.setToolTip(item.title if media.is_url(item.source) else item.source)
            self.list.addItem(row)
        self._mark_current()

    def _mark_current(self):
        for index, item in enumerate(self.playlist.items):
            row = self.list.item(index)
            if row is None:
                return
            current = item is self.playing_item
            font = row.font()
            font.setBold(current)
            row.setFont(font)
            row.setText(("▶ " if current else "") + self._label(item))
            if current:
                self.list.scrollToItem(row)

    def _rows_to_items(self, rows):
        lookup = {id(it): it for it in self.playlist.items}
        return [lookup[r.data(Qt.ItemDataRole.UserRole)] for r in rows]

    def _sync_order(self):
        self.playlist.reorder(self._rows_to_items(self.list.item(i) for i in range(self.list.count())))

    def _list_activated(self, row):
        # Enter and double-click can both fire for one action; load only once.
        item = self._rows_to_items([row])[0]
        now = time.monotonic()
        if item is self.playing_item and now - getattr(self, "_activated_at", 0) < 0.5:
            return
        self._activated_at = now
        self._failures = 0
        self.play_item(item)

    def remove_selected(self):
        doomed = self._rows_to_items(self.list.selectedItems())
        if doomed:
            self.playlist.remove(doomed)
            self._rebuild_list()

    def clear_playlist(self):
        self.stop()
        self.playlist.clear()
        self.playing_item = None
        self.engine.source = None
        self._rebuild_list()
        self.setWindowTitle(f"{APP_NAME} - {CREDIT}")

    def toggle_playlist(self):
        if self.isFullScreen() or self.mini:
            self.flash("Leave fullscreen or mini player to see the playlist")
            self.playlist_button.setChecked(False)
            return
        self.dock.setVisible(self.dock.isHidden())
        self.playlist_button.setChecked(not self.dock.isHidden())

    # ================= transport =======================================
    def toggle_play(self):
        if self.playing_item is None:
            if self.playlist.items:
                target = self.playlist.current or self.playlist.step(1) or self.playlist.items[0]
                if target:
                    self.play_item(target)
            else:
                self.open_files_dialog()
            return
        if self.snapshot_state() in (IDLE, ENDED, ERROR):
            self.play_item(self.playing_item)
        else:
            self.engine.toggle_pause()

    def snapshot_state(self):
        return self.engine.poll().state

    def stop(self):
        self.engine.stop()
        self._render(self.engine.poll())

    def step(self, direction):
        self._failures = 0
        item = self.playlist.step(direction)
        if item:
            self.play_item(item)
        else:
            self.flash("End of playlist" if direction > 0 else "Start of playlist")

    def seek_to(self, ms):
        self.engine.seek(ms)

    def seek_by(self, delta):
        if self.engine.seek_relative(delta):
            self.flash(f"Seek {delta // 1000:+d} s")

    def frame_step(self):
        self.engine.frame_step()

    def jump_dialog(self):
        if not self.engine.poll().seekable:
            self.flash("This media cannot be seeked")
            return
        text, ok = QInputDialog.getText(self, "Jump to Time", "Time (h:mm:ss, m:ss or seconds):",
                                        text=media.format_time(self.engine.poll().time))
        if ok:
            ms = media.parse_time(text)
            if ms is None:
                self.flash("Invalid time")
            else:
                self.engine.seek(ms)

    def set_rate(self, rate):
        self.engine.set_rate(rate)
        self.speed_button.setText(f"{self.engine.rate:.2f}x")
        for action in self.speed_group.actions():
            action.setChecked(False)
        if self.engine.rate in self.speed_actions:
            self.speed_actions[self.engine.rate].setChecked(True)
        self.flash(f"Speed {self.engine.rate:g}x")

    def nudge_rate(self, direction):
        rate = self.engine.rate
        if direction > 0:
            self.set_rate(next((s for s in SPEEDS if s > rate + 1e-6), SPEEDS[-1]))
        else:
            self.set_rate(next((s for s in reversed(SPEEDS) if s < rate - 1e-6), SPEEDS[0]))

    def toggle_shuffle(self):
        self.set_shuffle(not self.playlist.shuffle)

    def set_shuffle(self, enabled):
        self.playlist.set_shuffle(enabled)
        self.shuffle_button.setChecked(enabled)
        self.shuffle_action.setChecked(enabled)

    def cycle_repeat(self):
        self.set_repeat(REPEAT_MODES[(REPEAT_MODES.index(self.playlist.repeat) + 1) % 3])

    def set_repeat(self, mode):
        self.playlist.repeat = mode
        self.repeat_button.setText(f"Repeat: {mode}")
        self.repeat_button.setChecked(mode != REPEAT_OFF)
        self.repeat_actions[mode].setChecked(True)

    # ================= volume ==========================================
    def set_volume(self, value):
        self.engine.set_volume(value)
        if self.engine.muted and self.sender() is self.volume_slider:
            self.engine.set_muted(False)
        self._show_volume()

    def change_volume(self, delta):
        if self.engine.muted:
            self.engine.set_muted(False)
        self.volume_slider.setValue(self.engine.volume + delta)
        self._show_volume()
        self.flash(f"Volume {self.engine.volume}%")

    def toggle_mute(self):
        self.engine.set_muted(not self.engine.muted)
        self._show_volume()

    def _show_volume(self):
        muted = self.engine.muted
        self.mute_button.setChecked(muted)
        self.mute_button.setText("Muted" if muted else "Vol")
        if hasattr(self, "mute_action"):
            self.mute_action.setChecked(muted)
        self.volume_label.setText(f"{self.engine.volume}%")

    # ================= tracks and subtitles ============================
    def _fill_tracks(self, menu, kind):
        menu.clear()
        audio = kind == "audio"
        tracks = self.engine.audio_tracks() if audio else self.engine.subtitle_tracks()
        current = self.engine.audio_track() if audio else self.engine.subtitle_track()
        if not tracks:
            menu.addAction(f"No {kind} tracks").setEnabled(False)
            return
        for track_id, name in tracks:
            action = menu.addAction(name or f"Track {track_id}")
            action.setCheckable(True)
            action.setChecked(track_id == current)
            setter = self.engine.set_audio_track if audio else self.engine.set_subtitle_track
            action.triggered.connect(lambda _=False, i=track_id, f=setter: f(i))

    def cycle_track(self, kind):
        name = self.engine.cycle_track(kind)
        self.flash(f"{kind.capitalize()}: {name}" if name else f"No {kind} tracks")

    def subtitle_dialog(self):
        if self.playing_item is None:
            self.flash("Open a video first")
            return
        folder = self.settings.value("last_dir", "", str)
        if not media.is_url(self.playing_item.source):
            folder = os.path.dirname(self.playing_item.source)
        path, _ = QFileDialog.getOpenFileName(self, "Load subtitle", folder,
                                              "Subtitles (*.srt *.vtt *.ass *.ssa *.sub);;All files (*)")
        if path:
            self.load_subtitle(path)

    def load_subtitle(self, path):
        if self.playing_item is None or self.engine.poll().state in (IDLE, ENDED, ERROR):
            self.flash("Play a video first, then load the subtitle")
            return False
        if not os.path.isfile(path) or not self.engine.add_subtitle(path):
            self.flash("Could not load that subtitle file")
            return False
        if path not in self.playing_item.subtitles:
            self.playing_item.subtitles += (path,)
        self.flash(f"Subtitle loaded: {os.path.basename(path)}")
        return True

    def nudge_delay(self, delta):
        self.set_delay(self.engine.sub_delay + delta)

    def set_delay(self, ms):
        self.engine.set_sub_delay(ms)
        if self.playing_item:
            self.playing_item.sub_delay = self.engine.sub_delay
        self.flash(f"Subtitle delay {self.engine.sub_delay:+d} ms")

    def delay_dialog(self):
        value, ok = QInputDialog.getInt(self, "Subtitle Delay",
                                        "Delay in ms (positive = later):",
                                        self.engine.sub_delay, -600000, 600000, 50)
        if ok:
            self.set_delay(value)

    # ================= picture and window modes ========================
    def set_aspect(self, mode):
        self.aspect_mode = mode
        self.aspect_actions[mode].setChecked(True)
        if mode == "crop":
            self.engine.set_aspect(None, self._crop_geometry())
        else:
            self.engine.set_aspect(None if mode == "fit" else mode, None)
        self.flash(f"Aspect: {dict(map(reversed, ASPECTS))[mode]}")

    def cycle_aspect(self):
        keys = [k for _, k in ASPECTS]
        self.set_aspect(keys[(keys.index(self.aspect_mode) + 1) % len(keys)])

    def _crop_geometry(self):
        return f"{max(1, self.video.width())}:{max(1, self.video.height())}"

    def _refresh_crop(self):
        if getattr(self, "aspect_mode", "fit") == "crop":
            self.engine.set_aspect(None, self._crop_geometry())

    def toggle_fullscreen(self):
        if self.isFullScreen():
            maximized = self._before_full["maximized"] if self._before_full else False
            self.showMaximized() if maximized else self.showNormal()
            self._show_chrome()
            if self._before_full and self._before_full["dock"]:
                self.dock.show()
            self._before_full = None
            return
        if self.mini:
            self.toggle_mini()
        self._before_full = {"maximized": self.isMaximized(), "dock": not self.dock.isHidden()}
        self.dock.hide()
        self.showFullScreen()
        self._last_activity = time.monotonic()
        self._last_mouse = QCursor.pos()

    def toggle_mini(self):
        if not self.mini:
            if self.isFullScreen():
                self.toggle_fullscreen()
            self._before_mini = {"geometry": self.saveGeometry(), "dock": not self.dock.isHidden(),
                                 "top": self.top_action.isChecked()}
            self.mini = True
            self.dock.hide()
            self.menuBar().hide()
            self._compact(True)
            if self.isMaximized():
                self.showNormal()
            self.resize(480, 340)
            self.top_action.setChecked(True)
        else:
            self.mini = False
            self._compact(False)
            self.menuBar().show()
            self.top_action.setChecked(self._before_mini["top"])
            self.restoreGeometry(self._before_mini["geometry"])
            if self._before_mini["dock"]:
                self.dock.show()
        self.apply_on_top()
        self.mini_button.setChecked(self.mini)
        self.mini_action.setChecked(self.mini)

    def _compact(self, compact):
        for widget in (self.frame_button, self.shuffle_button, self.repeat_button, self.speed_button,
                       self.playlist_button, self.full_button, self.volume_label, self.status,
                       self.prev_button, self.next_button, self.stop_button):
            widget.setVisible(not compact)
        self.volume_slider.setFixedWidth(80 if compact else 110)

    def apply_on_top(self):
        # QWindow.setFlag keeps the native window, so the video stays attached
        # (QWidget.setWindowFlag would recreate it).
        handle = self.windowHandle()
        if handle is None:
            return
        on = self.top_action.isChecked()
        handle.setFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        if sys.platform == "win32":
            from ctypes import wintypes
            set_pos = ctypes.windll.user32.SetWindowPos
            set_pos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
            set_pos(int(self.winId()), -1 if on else -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    def escape(self):
        if self.isFullScreen():
            self.toggle_fullscreen()
        elif self.mini:
            self.toggle_mini()

    def changeEvent(self, event):
        super().changeEvent(event)
        # Fullscreen can also be left by the OS; bring the controls back.
        if event.type() == QEvent.Type.WindowStateChange and not self.isFullScreen():
            if hasattr(self, "controls"):
                self._show_chrome()

    def _show_chrome(self):
        self.controls.show()
        if not self.mini:
            self.menuBar().show()
        self._show_cursor()

    def _hide_cursor(self):
        if not self._cursor_hidden:
            QApplication.setOverrideCursor(Qt.CursorShape.BlankCursor)
            self._cursor_hidden = True

    def _show_cursor(self):
        if self._cursor_hidden:
            QApplication.restoreOverrideCursor()
            self._cursor_hidden = False

    def _auto_hide(self):
        """Polled: mouse moves over the native video window do not reach Qt reliably."""
        position, now = QCursor.pos(), time.monotonic()
        if position != self._last_mouse:
            self._last_mouse, self._last_activity = position, now
            if self.isFullScreen():
                self._show_chrome()
            return
        if not self.isFullScreen() or now - self._last_activity < HIDE_AFTER:
            return
        busy = (QApplication.activePopupWidget() or QApplication.activeModalWidget()
                or self.seekbar.dragging or self.volume_slider.isSliderDown()
                or (not self.controls.isHidden()
                    and self.controls.rect().contains(self.controls.mapFromGlobal(position))))
        if not busy and self.isActiveWindow():
            self.controls.hide()
            self.menuBar().hide()
            self._hide_cursor()

    def _context_menu(self, point):
        self._show_cursor()
        menu = QMenu(self)
        for text, slot in (("Play / Pause", self.toggle_play), ("Stop", self.stop),
                           ("Fullscreen", self.toggle_fullscreen), ("Mini Player", self.toggle_mini),
                           ("Open File...", self.open_files_dialog),
                           ("Load Subtitle File...", self.subtitle_dialog),
                           ("Effects and Filters...", lambda: self.show_effects(0))):
            menu.addAction(text).triggered.connect(lambda _=False, f=slot: f())
        menu.exec(point)

    def show_effects(self, tab):
        if self.effects is None:
            self.effects = EffectsDialog(self.engine, self, self.eq_state)
            self.effects.changed.connect(
                lambda: setattr(self, "eq_state", self.effects.equalizer_state()))
        self.effects.tabs.setCurrentIndex(tab)
        self.effects.show()
        self.effects.raise_()

    def toggle_hardware(self):
        self.engine.hardware = self.hw_action.isChecked()
        state = self.engine.poll()
        if self.playing_item and state.state in (PLAYING, PAUSED):
            position, paused = state.time, state.state == PAUSED
            self.play_item(self.playing_item)

            def resume(tries=40):
                if self.engine.poll().state == PLAYING:
                    self.engine.seek(position)
                    if paused:
                        self.engine.pause()
                elif tries:
                    QTimer.singleShot(100, lambda: resume(tries - 1))
            QTimer.singleShot(100, resume)

    def about(self):
        QMessageBox.about(self, f"About {APP_NAME}",
                          f"<h3>{APP_NAME} {__version__}</h3><p><b>{CREDIT}</b></p>"
                          f"<p>Playback by libVLC {self.engine.vlc.libvlc_get_version().decode()} "
                          "(VideoLAN, LGPL). Interface built with PyQt6 (GPL).</p>")

    # ================= periodic update =================================
    def _tick(self):
        self._auto_hide()
        snapshot = self.engine.poll()
        if snapshot.state == ENDED:
            self._handle_end(snapshot)
        elif snapshot.state == ERROR:
            item = self.playing_item
            self.engine.stop()
            self._handle_failure(f"Cannot play: {item.title if item else 'media'}")
        else:
            self._render(snapshot)
            if snapshot.state == PLAYING:
                if snapshot.time > 500:
                    self._failures = 0
                self._update_details(snapshot)

    def _handle_end(self, snapshot):
        item = self.playing_item
        played = self.engine.started
        children = [] if played else self.engine.subitems()
        self.engine.stop()
        if item is None:
            return
        if children:  # a remote playlist: replace the entry with its contents
            position = self.playlist.index_of(item)
            new_items = [Item(source) for source in children]
            self.playlist.add(new_items, position if position >= 0 else None)
            self.playlist.remove([item])
            self._rebuild_list()
            self.play_item(new_items[0])
            return
        if not played and snapshot.length <= 0:
            self._handle_failure(f"Cannot play: {item.title}")
            return
        following = self.playlist.step(1, auto=True)
        if following:
            self.play_item(following)
        else:
            self._render(self.engine.poll())

    def _handle_failure(self, message):
        """Skip a broken entry without looping forever over a broken playlist."""
        self._failures += 1
        self.flash(message)
        self.playing_item = self.playlist.current if self.playlist.current else self.playing_item
        following = None
        if self._failures < len(self.playlist) and self.playlist.repeat != REPEAT_ONE:
            following = self.playlist.step(1)
        if following:
            QTimer.singleShot(0, lambda: self.playlist.current is following and self.play_item(following))
        else:
            self.engine.stop()
            self._mark_current()
            self._render(self.engine.poll())

    def _update_details(self, snapshot):
        item = self.playing_item
        if item is None:
            return
        changed = False
        if snapshot.length > 0 and item.duration != snapshot.length:
            item.duration, changed = snapshot.length, True
        if self._meta_due and time.monotonic() > self._meta_due:
            self._meta_due = 0.0
            meta = self.engine.metadata()
            title, artist = meta.get("title", ""), meta.get("artist", "")
            # libVLC reports the file name as title when there is no tag.
            if title and title != os.path.basename(item.source):
                item.title = f"{artist} - {title}" if artist else title
                changed = True
                self.setWindowTitle(f"{item.title} - {APP_NAME} - {CREDIT}")
        if changed:
            self._mark_current()

    def _render(self, snapshot):
        self.snapshot = snapshot
        playing = snapshot.state in (PLAYING, OPENING)
        self.play_button.setText("❚❚" if playing else "▶")
        self.time_label.setText(media.format_time(snapshot.time))
        self.length_label.setText(media.format_time(snapshot.length) if snapshot.length else
                                  ("LIVE" if snapshot.state == PLAYING else "00:00"))
        self.seekbar.set_progress(snapshot.time, snapshot.length, snapshot.seekable)
        item = self.playing_item
        if item is None:
            self.video.set_message(APP_NAME, "Drop files here or press Ctrl+O", False)
        else:
            detail = {OPENING: "Opening...", IDLE: "Stopped", PAUSED: "Paused"}.get(snapshot.state, "Now playing")
            self.video.set_message(item.title, detail, snapshot.has_video)
        self._keep_awake(snapshot.state == PLAYING and snapshot.has_video)

    def _keep_awake(self, awake):
        if sys.platform == "win32" and awake != self._awake:
            ES_CONTINUOUS, ES_SYSTEM, ES_DISPLAY = 0x80000000, 0x1, 0x2
            ctypes.windll.kernel32.SetThreadExecutionState(
                ES_CONTINUOUS | ((ES_SYSTEM | ES_DISPLAY) if awake else 0))
        self._awake = awake
