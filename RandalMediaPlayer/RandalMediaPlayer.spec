# PyInstaller build recipe:  pyinstaller RandalMediaPlayer.spec
# If 64-bit VLC is found on the build PC (or VLC_DIR points to it) its engine is
# packed inside the EXE, so the target PC does not need VLC installed.
import os
import sys

datas = [("assets/icon.ico", "assets")]
vlc_dir = os.environ.get("VLC_DIR")
if vlc_dir is None and sys.platform == "win32":
    vlc_dir = os.path.join(os.environ.get("ProgramW6432", r"C:\Program Files"), "VideoLAN", "VLC")
if vlc_dir and os.path.isfile(os.path.join(vlc_dir, "libvlc.dll")):
    print("Bundling VLC engine from", vlc_dir)
    for name in ("libvlc.dll", "libvlccore.dll", "COPYING.txt"):
        if os.path.isfile(os.path.join(vlc_dir, name)):
            datas.append((os.path.join(vlc_dir, name), "vlc"))
    datas.append((os.path.join(vlc_dir, "plugins"), os.path.join("vlc", "plugins")))
else:
    print("VLC not bundled: the EXE will use the VLC installed on the target PC.")

a = Analysis(["run.py"], pathex=["."], datas=datas, hiddenimports=["vlc"],
             excludes=["tkinter", "PyQt6.QtPdf", "PyQt6.QtNetwork", "PyQt6.QtQml", "PyQt6.QtQuick"])
# Drop large Qt parts this widgets-only app never uses.
unused = ("opengl32sw.dll", "qt6pdf", "qt6network", "qt6quick", "qt6qml", "translations", "qpdf.dll")
a.binaries = [b for b in a.binaries if not any(u in b[0].lower() for u in unused)]
a.datas = [d for d in a.datas if not any(u in d[0].lower() for u in unused)]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="RandalMediaPlayer", console=False,
          upx=False, icon="assets/icon.ico", version="version_info.txt")
