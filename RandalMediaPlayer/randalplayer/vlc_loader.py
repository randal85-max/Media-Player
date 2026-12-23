"""Locate libVLC (bundled copy, user choice or installed VLC) and import python-vlc."""
import ctypes
import importlib
import os
import sys


def candidate_dirs(user_dir=None):
    dirs = []
    if user_dir:
        dirs.append(user_dir)
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        dirs.append(os.path.join(frozen_root, "vlc"))
    exe_dir = os.path.dirname(os.path.abspath(sys.executable if frozen_root else sys.argv[0]))
    dirs.append(os.path.join(exe_dir, "vlc"))
    if sys.platform == "win32":
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\VideoLAN\VLC", 0,
                                    winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                    dirs.append(winreg.QueryValueEx(key, "InstallDir")[0])
            except OSError:
                pass
        for variable in ("ProgramW6432", "ProgramFiles"):
            if os.environ.get(variable):
                dirs.append(os.path.join(os.environ[variable], "VideoLAN", "VLC"))
    elif sys.platform == "darwin":
        dirs.append("/Applications/VLC.app/Contents/MacOS/lib")
    return dirs


def load_vlc(user_dir=None):
    """Return the `vlc` module, or raise RuntimeError with a readable reason."""
    library = {"win32": "libvlc.dll", "darwin": "libvlc.dylib"}.get(sys.platform)
    if library:
        for folder in candidate_dirs(user_dir):
            path = os.path.join(folder, library)
            if not os.path.isfile(path):
                continue
            plugins = os.path.join(folder, "plugins")
            if sys.platform == "darwin" and not os.path.isdir(plugins):
                plugins = os.path.join(os.path.dirname(folder), "plugins")
            try:
                if sys.platform == "win32":
                    os.add_dll_directory(folder)
                    ctypes.CDLL(os.path.join(folder, "libvlccore.dll"))
                ctypes.CDLL(path)  # fails here for a 32-bit or damaged install
            except OSError:
                continue
            os.environ["PYTHON_VLC_LIB_PATH"] = path
            os.environ["PYTHON_VLC_MODULE_PATH"] = plugins
            os.environ["VLC_PLUGIN_PATH"] = plugins
            break
    try:
        sys.modules.pop("vlc", None)
        module = importlib.import_module("vlc")
        if module.libvlc_get_version() is None:
            raise RuntimeError("libVLC did not report a version")
    except (Exception, SystemExit) as error:  # python-vlc raises several types
        raise RuntimeError(f"libVLC could not be loaded: {error}") from error
    return module
