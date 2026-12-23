"""Application start-up: theme, error reporting, libVLC discovery."""
import os
import sys
import tempfile
import traceback

from PyQt6.QtCore import QSettings, QStandardPaths
from PyQt6.QtGui import QColor, QIcon, QPalette
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from . import APP_NAME, APP_ORG, CREDIT, __version__
from .engine import Engine
from .vlc_loader import load_vlc

STYLE = """
QMainWindow, QDialog { background: #161616; }
QMenuBar { background: #1c1c1c; color: #e6e6e6; }
QMenuBar::item:selected, QMenu::item:selected { background: #ff8c1a; color: black; }
QMenu { background: #202020; color: #e6e6e6; border: 1px solid #3a3a3a; }
QMenu::item:disabled { color: #6c6c6c; }
QToolButton { color: #e6e6e6; background: transparent; border: none; border-radius: 4px;
              padding: 5px 8px; font-size: 14px; }
QToolButton:hover { background: #333333; }
QToolButton:checked { color: #ff8c1a; background: #2a2a2a; }
QListWidget { background: #1a1a1a; color: #e6e6e6; border: none; }
QListWidget::item { padding: 5px; }
QListWidget::item:selected { background: #3a3a3a; }
QLabel#credit { color: #ff8c1a; }
"""


def dark_palette():
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, colour in ((roles.Window, "#161616"), (roles.WindowText, "#e6e6e6"),
                         (roles.Base, "#1c1c1c"), (roles.AlternateBase, "#242424"),
                         (roles.Text, "#e6e6e6"), (roles.Button, "#262626"),
                         (roles.ButtonText, "#e6e6e6"), (roles.ToolTipBase, "#262626"),
                         (roles.ToolTipText, "#ffffff"), (roles.Highlight, "#ff8c1a"),
                         (roles.HighlightedText, "#000000")):
        palette.setColor(role, QColor(colour))
    return palette


def log_path():
    folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        folder = tempfile.gettempdir()
    return os.path.join(folder, "error.log")


def install_excepthook():
    """Log unexpected errors and show them instead of closing silently."""
    showing = []

    def hook(kind, value, trace):
        text = "".join(traceback.format_exception(kind, value, trace))
        try:
            with open(log_path(), "a", encoding="utf-8") as handle:
                handle.write(text + "\n")
        except OSError:
            pass
        if sys.stderr:
            sys.stderr.write(text)
        # A repeating error (for example from a timer) must not stack dialogs.
        if QApplication.instance() and not showing:
            showing.append(True)
            try:
                QMessageBox.warning(None, APP_NAME,
                                    f"Unexpected error: {value}\n\nDetails: {log_path()}")
            finally:
                showing.clear()
    sys.excepthook = hook


def icon_path():
    root = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "assets", "icon.ico")


def make_settings():
    override = os.environ.get("RMP_SETTINGS")
    if override:
        return QSettings(override, QSettings.Format.IniFormat)
    return QSettings(APP_ORG, APP_NAME)


def create_engine(settings, extra_args):
    """Start libVLC, offering to locate VLC if it cannot be found."""
    while True:
        try:
            vlc = load_vlc(settings.value("vlc_dir", "", str) or None)
            return Engine(vlc, extra_args, settings.value("hardware", True, bool))
        except Exception as error:  # noqa: BLE001 - shown to the user
            box = QMessageBox(QMessageBox.Icon.Critical, APP_NAME,
                              "The playback engine (VLC) was not found.\n\n"
                              "Install the free 64-bit VLC media player from videolan.org, "
                              "then start this app again.\n\n" + CREDIT)
            box.setDetailedText(str(error))
            locate = box.addButton("Locate VLC folder...", QMessageBox.ButtonRole.ActionRole)
            box.addButton(QMessageBox.StandardButton.Close)
            box.exec()
            if box.clickedButton() is not locate:
                return None
            folder = QFileDialog.getExistingDirectory(None, "Select the VLC folder")
            if not folder:
                return None
            settings.setValue("vlc_dir", folder)


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if sys.platform.startswith("linux"):
        # libVLC can only embed video into an X11 window (XWayland on Wayland).
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ORG)
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(icon_path()))
    app.setPalette(dark_palette())
    app.setStyleSheet(STYLE)
    install_excepthook()

    settings = make_settings()
    extra = os.environ.get("RMP_VLC_ARGS", "").split()
    engine = create_engine(settings, extra)
    if engine is None:
        return 1

    from .mainwindow import MainWindow
    window = MainWindow(engine, settings)
    window.show()
    files = [a for a in app.arguments()[1:] if not a.startswith("--")]
    if files:
        window.open_sources(files, play=True)
    try:
        return app.exec()
    finally:
        engine.release()
