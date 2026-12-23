"""End-to-end tests: the real window driving real libVLC.

Needs a display, an audio device and sample media in $RMP_MEDIA (see make_media.sh).
"""
import functools
import http.server
import os
import shutil
import subprocess
import threading
import time

import pytest
from range_server import RangeHandler

MEDIA = os.environ.get("RMP_MEDIA", "")
pytestmark = pytest.mark.skipif(not os.path.isdir(MEDIA), reason="set RMP_MEDIA to run")

from PyQt6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl  # noqa: E402
from PyQt6.QtGui import QDropEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from randalplayer import CREDIT  # noqa: E402
from randalplayer.app import dark_palette, make_settings, STYLE  # noqa: E402
from randalplayer.engine import IDLE, PAUSED, PLAYING, Engine  # noqa: E402
from randalplayer.mainwindow import MainWindow  # noqa: E402
from randalplayer.vlc_loader import load_vlc  # noqa: E402

errors = []


def f(name):
    return os.path.join(MEDIA, name)


def wait(condition, timeout=8.0, what="condition"):
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if condition():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def pause_for(seconds):
    end = time.time() + seconds
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.02)


@pytest.fixture(scope="session")
def qapp():
    import sys
    sys.excepthook = lambda *a: errors.append(a)
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    app.setStyleSheet(STYLE)
    return app


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("RMP_SETTINGS", str(tmp_path / "s.ini"))
    engine = Engine(load_vlc(), os.environ.get("RMP_VLC_ARGS", "").split())
    window = MainWindow(engine, make_settings())
    window.show()
    window.activateWindow()
    pause_for(0.2)
    yield window
    window.close()
    pause_for(0.1)
    engine.release()
    assert not errors, errors


def state(w):
    return w.engine.poll()


def play(w, name, **kw):
    w.open_sources([f(name)], play=True, **kw)
    wait(lambda: state(w).state == PLAYING and state(w).time > 100, what=f"play {name}")


def key(w, k, mod=Qt.KeyboardModifier.NoModifier):
    QTest.keyClick(w, k, mod)
    pause_for(0.15)


@pytest.mark.parametrize("name", ["multi.mkv", "clip ünïcode #1.mp4", "clip.avi", "clip.webm",
                                  "clip.mov", "tone.flac", "tone.mp3"])
def test_formats_play(win, name):
    play(win, name)
    s = state(win)
    wait(lambda: state(win).length > 11000, what="length")
    assert s.seekable or wait(lambda: state(win).seekable) is None
    if not name.startswith("tone"):
        wait(lambda: state(win).has_video, what="video output")


def test_credit_is_visible(win):
    assert CREDIT in win.windowTitle() and win.credit_label.text() == CREDIT and win.credit_label.isVisible()


def test_pause_resume_stop_replay(win):
    play(win, "multi.mkv")
    key(win, Qt.Key.Key_Space)
    wait(lambda: state(win).state == PAUSED)
    t = state(win).time
    pause_for(0.6)
    assert abs(state(win).time - t) < 150 and win.play_button.text() == "▶"
    key(win, Qt.Key.Key_Space)
    wait(lambda: state(win).state == PLAYING and state(win).time > t + 200)
    key(win, Qt.Key.Key_S)
    wait(lambda: state(win).state == IDLE)
    assert win.time_label.text() == "00:00"
    key(win, Qt.Key.Key_Space)
    wait(lambda: state(win).state == PLAYING)


def test_seek_keys_and_bar(win):
    play(win, "multi.mkv")
    key(win, Qt.Key.Key_Space)
    wait(lambda: state(win).state == PAUSED)
    win.seek_to(1000)
    pause_for(0.3)
    key(win, Qt.Key.Key_Right)
    assert state(win).time == pytest.approx(6000, abs=50)
    key(win, Qt.Key.Key_Left)
    assert state(win).time == pytest.approx(1000, abs=50)
    key(win, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert state(win).time == pytest.approx(11000, abs=50)
    key(win, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
    assert state(win).time == 0
    bar = win.seekbar
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=QPoint(bar.width() // 2, 10))
    pause_for(0.2)
    assert state(win).time == pytest.approx(6000, abs=250)
    key(win, Qt.Key.Key_Space)
    wait(lambda: state(win).state == PLAYING)
    pause_for(1.0)
    assert 6000 < state(win).time < 9000


@pytest.mark.parametrize("delay", [0.0, 0.05, 0.3])
def test_frame_step_even_when_hammered(win, delay):
    play(win, "multi.mkv")
    win.frame_step()
    wait(lambda: state(win).state == PAUSED)
    pause_for(delay)
    before = win.engine.player.get_time()
    for _ in range(40):  # like a held key
        win.frame_step()
        pause_for(0.03)
    for _ in range(10):
        key(win, Qt.Key.Key_E)
    pause_for(0.4)
    assert state(win).state == PAUSED
    assert win.engine.player.get_time() > before + 300
    key(win, Qt.Key.Key_Space)
    wait(lambda: state(win).state == PLAYING and state(win).time > before + 800)


def test_speed(win):
    play(win, "multi.mkv")
    for _ in range(12):
        key(win, Qt.Key.Key_BracketRight)
    assert win.engine.rate == 4.0 and win.engine.player.get_rate() == pytest.approx(4.0)
    for _ in range(12):
        key(win, Qt.Key.Key_BracketLeft)
    assert win.engine.rate == 0.25
    play(win, "clip.mov", replace=True)
    pause_for(0.3)
    assert win.engine.player.get_rate() == pytest.approx(0.25)
    key(win, Qt.Key.Key_Equal)
    assert win.engine.player.get_rate() == pytest.approx(1.0)


def test_volume_and_mute(win):
    play(win, "tone.flac")
    win.volume_slider.setValue(200)
    wait(lambda: win.engine.player.audio_get_volume() >= 198, what="200%")
    key(win, Qt.Key.Key_Up)
    assert win.engine.volume == 200
    key(win, Qt.Key.Key_M)
    wait(lambda: win.engine.player.audio_get_volume() == 0)
    play(win, "tone.mp3", replace=True)
    pause_for(0.6)
    assert win.engine.player.audio_get_volume() == 0 and win.mute_button.isChecked()
    key(win, Qt.Key.Key_M)
    wait(lambda: win.engine.player.audio_get_volume() >= 198)
    key(win, Qt.Key.Key_Down)
    wait(lambda: abs(win.engine.player.audio_get_volume() - 195) <= 1)


def test_tracks_and_subtitles(win):
    play(win, "multi.mkv")
    wait(lambda: len(win.engine.audio_tracks()) == 3 and len(win.engine.subtitle_tracks()) == 3, what="tracks")
    first = win.engine.audio_track()
    key(win, Qt.Key.Key_B)
    wait(lambda: win.engine.audio_track() not in (first, -1))
    seen = set()
    for _ in range(3):
        key(win, Qt.Key.Key_V)
        seen.add(win.engine.subtitle_track())
    assert len(seen) == 3
    win._fill_tracks(win.audio_menu, "audio")
    win.audio_menu.actions()[1].trigger()
    wait(lambda: win.engine.audio_track() == first)
    for name in ("ext.srt", "ext.ass", "ext.vtt"):
        count = len(win.engine.subtitle_tracks())
        assert win.load_subtitle(f(name))
        wait(lambda c=count: len(win.engine.subtitle_tracks()) > c, what=name)
    key(win, Qt.Key.Key_H)
    key(win, Qt.Key.Key_H)
    wait(lambda: win.engine.player.video_get_spu_delay() == 100000)
    key(win, Qt.Key.Key_G)
    key(win, Qt.Key.Key_G)
    key(win, Qt.Key.Key_G)
    wait(lambda: win.engine.player.video_get_spu_delay() == -50000)
    key(win, Qt.Key.Key_J)
    assert win.engine.sub_delay == 0


def test_subtitle_without_video_is_refused(win):
    assert not win.load_subtitle(f("ext.srt"))


def test_aspect_and_filters(win):
    play(win, "multi.mkv")
    for expected in ("16:9", "4:3", "crop", "fit"):
        key(win, Qt.Key.Key_A)
        assert win.aspect_mode == expected
    win.set_aspect("crop")
    win.resize(900, 700)
    pause_for(0.4)
    assert win.engine.crop == f"{win.video.width()}:{win.video.height()}"
    win.show_effects(1)
    win.effects.video["brightness"].setValue(150)
    win.effects.video["contrast"].setValue(60)
    win.effects.video["saturation"].setValue(300)
    pause_for(0.4)
    assert win.engine.player.video_get_adjust_float(win.engine.vlc.VideoAdjustOption.Brightness) == pytest.approx(1.5)
    win.effects.reset_video()
    assert win.engine.adjust == {"brightness": 1.0, "contrast": 1.0, "saturation": 1.0}
    assert state(win).state == PLAYING


def test_equalizer(win, tmp_path):
    play(win, "tone.flac")
    win.show_effects(0)
    d = win.effects
    assert len(d.sliders) == 11 and len(win.engine.band_frequencies()) == 10 and len(d.presets) >= 10
    d.sliders[3].setValue(120)
    assert d.enable.isChecked() and win.eq_state["gains"][2] == 12.0
    for index in range(1, d.preset.count()):
        d.preset.setCurrentIndex(index)
        d._choose_preset(index)
    d.reset_equalizer()
    d.enable.setChecked(False)
    assert win.engine._equalizer is None and state(win).state == PLAYING


def level(seconds=1.0):
    """Loudness of what reaches the sound server."""
    import array
    import math
    proc = subprocess.run(f"timeout {seconds} parec -d null.monitor --format=s16le --rate=44100 "
                          "--channels=1 --latency-msec=50", shell=True, capture_output=True)
    data = array.array("h", proc.stdout[: len(proc.stdout) // 2 * 2])
    tail = data[len(data) // 3:]
    return math.sqrt(sum(x * x for x in tail) / max(1, len(tail)))


@pytest.mark.skipif(not shutil.which("parec"), reason="needs PulseAudio")
def test_boost_equalizer_and_mute_change_the_sound(win):
    win.set_repeat("one")
    play(win, "tone.flac")
    pause_for(1.0)
    normal = level()
    win.volume_slider.setValue(200)
    pause_for(1.0)
    boosted = level()
    win.volume_slider.setValue(100)
    win.engine.set_equalizer(-20.0, [0.0] * 10)
    pause_for(1.0)
    quiet = level()
    win.engine.set_equalizer(gains=None)
    win.toggle_mute()
    pause_for(1.0)
    muted = level()
    print(f"\nlevels normal={normal:.0f} boost={boosted:.0f} eq-cut={quiet:.0f} muted={muted:.0f}")
    assert normal > 100 and boosted > normal * 1.5 and quiet < normal * 0.5 and muted < 5


def test_playlist_advance_repeat_shuffle(win):
    win.open_sources([f("short.wav"), f("tone.mp3")], play=True)
    wait(lambda: win.playing_item and win.playing_item.source.endswith("tone.mp3"), what="auto next")
    key(win, Qt.Key.Key_P)
    wait(lambda: win.playing_item.source.endswith("short.wav"))
    win.set_repeat("one")
    wait(lambda: state(win).state == PLAYING)
    pause_for(4.5)
    assert win.playing_item.source.endswith("short.wav") and state(win).state == PLAYING
    win.set_repeat("off")
    key(win, Qt.Key.Key_N)
    key(win, Qt.Key.Key_N)
    assert "End of playlist" in win.status.text()
    key(win, Qt.Key.Key_L)
    assert win.playlist.repeat == "all"
    key(win, Qt.Key.Key_R)
    assert win.playlist.shuffle and win.shuffle_button.isChecked()


def test_end_of_playlist_stops_cleanly(win):
    play(win, "short.wav")
    wait(lambda: state(win).state == IDLE, what="stop at end")
    assert win.play_button.text() == "▶"
    key(win, Qt.Key.Key_Space)
    wait(lambda: state(win).state == PLAYING)


def test_broken_files_are_skipped_without_looping(win, tmp_path):
    shutil.copy(f("corrupt.mp4"), tmp_path / "bad1.mp4")
    (tmp_path / "bad2.mkv").write_bytes(b"")
    win.set_repeat("all")
    win.open_sources([str(tmp_path / "bad1.mp4"), str(tmp_path / "bad2.mkv")], play=True)
    pause_for(5)
    assert state(win).state == IDLE and "Cannot play" in win.status.text() + win.status.toolTip()
    win.clear_playlist()
    win.open_sources([str(tmp_path / "bad1.mp4"), f("tone.mp3")], play=True)
    wait(lambda: win.playing_item.source.endswith("tone.mp3") and state(win).state == PLAYING, what="skip")


def test_missing_file_and_folder_drop(win, tmp_path):
    win.open_sources([str(tmp_path / "nope.mp4")], play=True)
    assert "Not found" in win.status.text()
    folder = tmp_path / "album"
    folder.mkdir()
    for i in (10, 2, 1):
        shutil.copy(f("tone.mp3"), folder / f"t{i}.mp3")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(folder))])
    event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    win.dropEvent(event)
    assert [i.title for i in win.playlist.items] == ["t1.mp3", "t2.mp3", "t10.mp3"]
    wait(lambda: state(win).state == PLAYING)
    os.remove(folder / "t2.mp3")
    win.step(1)
    wait(lambda: win.playing_item.title == "t10.mp3" and state(win).state == PLAYING, what="skip deleted")


def test_reorder_remove_and_playlist_focus(win):
    win.open_sources([f("tone.mp3"), f("tone.flac"), f("clip.mov")], play=True)
    wait(lambda: state(win).state == PLAYING)
    key(win, Qt.Key.Key_L, Qt.KeyboardModifier.ControlModifier)
    assert win.dock.isVisible()
    win.list.item(2).setSelected(True)
    win.list.move_rows([2], 0)
    assert [i.source for i in win.playlist.items][0].endswith("clip.mov") and win.list.count() == 3
    win.list.setFocus()
    before = win.engine.volume
    key(win.list, Qt.Key.Key_Down)
    assert win.engine.volume == before - 5
    key(win.list, Qt.Key.Key_Space)
    wait(lambda: state(win).state == PAUSED, what="space with playlist focused")
    win.list.clearSelection()
    win.list.item(0).setSelected(True)
    key(win.list, Qt.Key.Key_Delete)
    assert win.list.count() == 2 and len(win.playlist) == 2
    win.list.setCurrentRow(1)
    key(win.list, Qt.Key.Key_Return)
    wait(lambda: win.playing_item.source.endswith("tone.flac") and state(win).state == PLAYING)
    wait(lambda: "MyArtist - MyTitle" in win.windowTitle(), what="tags")
    win.clear_playlist()
    assert state(win).state == IDLE and win.list.count() == 0
    key(win, Qt.Key.Key_M)  # hotkeys stay safe with nothing loaded
    for k in (Qt.Key.Key_Right, Qt.Key.Key_E, Qt.Key.Key_V, Qt.Key.Key_B, Qt.Key.Key_A, Qt.Key.Key_N):
        key(win, k)


def test_m3u_import_export(win, tmp_path):
    win.open_sources([f("tone.mp3"), f("clip.mov")])
    out = str(tmp_path / "x.m3u8")
    assert win.export_playlist(out)
    win.clear_playlist()
    assert win.import_playlist(out) == 2 and win.list.count() == 2
    assert not win.export_playlist(str(tmp_path / "no" / "dir.m3u"))


@pytest.fixture
def server():
    handler = functools.partial(RangeHandler, directory=MEDIA)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.mark.parametrize("path", ["multi.mkv", "hls.m3u8", "tone.mp3"])
def test_http_and_hls(win, server, path):
    assert win.open_url(f"{server}/{path}")
    wait(lambda: state(win).state == PLAYING and state(win).time > 300, what=path)


def test_remote_plain_playlist_expands(win, server, tmp_path):
    name = os.path.join(MEDIA, "remote.m3u")
    with open(name, "w") as handle:
        handle.write("#EXTM3U\ntone.mp3\nclip.mov\n")
    assert win.open_url(f"{server}/remote.m3u")
    wait(lambda: len(win.playlist) == 2 and state(win).state == PLAYING, what="expand")


def test_dead_urls_report_and_bad_url_rejected(win):
    assert not win.open_url("notaurl") and not win.open_url("javascript://x")
    win.open_url("http://127.0.0.1:1/none.mp4")
    wait(lambda: "Cannot play" in win.status.toolTip(), what="http failure")
    win.status.setToolTip("")
    win.open_url("rtsp://127.0.0.1:1/none")
    wait(lambda: "Cannot play" in win.status.toolTip(), timeout=20, what="rtsp failure")


def test_fullscreen_autohide(win):
    play(win, "multi.mkv")
    win.dock.show()
    key(win, Qt.Key.Key_F)
    wait(win.isFullScreen)
    subprocess.run(["xdotool", "mousemove", "400", "100"])
    wait(lambda: not win.controls.isVisible() and not win.menuBar().isVisible(), timeout=5, what="hide")
    key(win, Qt.Key.Key_Space)   # hotkeys work while the menu bar is hidden
    wait(lambda: state(win).state == PAUSED)
    subprocess.run(["xdotool", "mousemove", "500", "200"])
    wait(lambda: win.controls.isVisible() and win.menuBar().isVisible(), what="show")
    wait(lambda: not win.controls.isVisible(), timeout=5, what="hide again")
    key(win, Qt.Key.Key_Escape)
    wait(lambda: not win.isFullScreen())
    pause_for(0.3)
    assert win.controls.isVisible() and win.menuBar().isVisible() and win.dock.isVisible()
    assert QApplication.overrideCursor() is None


def test_mini_player_keeps_video(win):
    play(win, "multi.mkv")
    handle = int(win.video.winId())
    key(win, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
    assert win.mini and not win.menuBar().isVisible()
    assert win.windowHandle().flags() & Qt.WindowType.WindowStaysOnTopHint
    pause_for(0.5)
    assert int(win.video.winId()) == handle and state(win).state == PLAYING
    key(win, Qt.Key.Key_F)
    wait(win.isFullScreen)
    assert not win.mini
    key(win, Qt.Key.Key_F)
    wait(lambda: not win.isFullScreen())
    win.toggle_mini()
    key(win, Qt.Key.Key_Escape)
    assert not win.mini and win.menuBar().isVisible()
    assert not win.windowHandle().flags() & Qt.WindowType.WindowStaysOnTopHint


def test_settings_persist(win):
    win.volume_slider.setValue(140)
    win.set_repeat("all")
    win.set_shuffle(True)
    win.show_effects(0)
    win.effects.sliders[1].setValue(55)
    win.close()
    again = MainWindow(win.engine, make_settings())
    assert again.engine.volume == 140 and again.playlist.repeat == "all" and again.playlist.shuffle
    assert again.eq_state["enabled"] and again.eq_state["gains"][0] == 5.5
    again.close()


def test_every_shortcut_is_unique_and_dialogs_open(win, monkeypatch):
    keys = [s.toString() for a in win.actions() for s in a.shortcuts()]
    assert len(keys) == len(set(keys)), keys
    monkeypatch.setattr(QMessageBox, "about", lambda *a: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    win.about()
    win._fill_tracks(win.sub_menu, "subtitle")
    assert not win.sub_menu.actions()[0].isEnabled()


def test_rapid_switching_stress(win):
    names = ["multi.mkv", "tone.mp3", "clip.webm", "tone.flac", "clip.avi"]
    win.open_sources([f(n) for n in names], play=True)
    win.set_repeat("all")
    for i in range(60):
        win.step(1)
        pause_for(0.01 * (i % 7))
        if i % 5 == 0:
            win.seek_to(3000)
        if i % 11 == 0:
            win.stop()
    win.step(1)
    wait(lambda: state(win).state == PLAYING)


def test_video_and_subtitle_dropped_together(win):
    play(win, "tone.mp3")
    win.open_sources([f("clip.mov"), f("ext.srt")], play=True)
    wait(lambda: len(win.engine.subtitle_tracks()) == 2, what="queued subtitle")


def test_external_subtitle_and_delay_survive_replay(win):
    play(win, "clip.mov")
    assert win.load_subtitle(f("ext.srt"))
    win.set_delay(200)
    wait(lambda: len(win.engine.subtitle_tracks()) == 2)
    win.stop()
    key(win, Qt.Key.Key_Space)
    wait(lambda: state(win).state == PLAYING and len(win.engine.subtitle_tracks()) == 2, what="subtitle back")
    pause_for(0.3)
    assert win.engine.sub_delay == 200 and win.engine.player.video_get_spu_delay() == 200000


def test_removing_the_last_playing_item_keeps_playlist_consistent(win):
    win.open_sources([f("tone.mp3"), f("short.wav")])
    win.play_item(win.playlist.items[1])
    wait(lambda: state(win).state == PLAYING)
    win.list.item(1).setSelected(True)
    win.remove_selected()
    wait(lambda: state(win).state == IDLE, what="end")
    assert win.playlist.current is None or win.playlist.current in win.playlist.items
    win.clear_playlist()
    assert state(win).state == IDLE


def test_error_dialog_does_not_stack(qapp, monkeypatch, tmp_path):
    import sys

    from randalplayer import app as app_module
    shown = []
    monkeypatch.setattr(app_module, "log_path", lambda: str(tmp_path / "e.log"))
    previous = sys.excepthook
    app_module.install_excepthook()

    def fake_warning(*a):
        shown.append(1)
        sys.excepthook(ValueError, ValueError("again"), None)

    monkeypatch.setattr(QMessageBox, "warning", fake_warning)
    sys.excepthook(ValueError, ValueError("first"), None)
    sys.excepthook = previous
    assert len(shown) == 1 and "again" in (tmp_path / "e.log").read_text()


def drag(start, end):
    """A real mouse drag, run while Qt keeps processing events."""
    script = (f"xdotool mousemove {start.x()} {start.y()} mousedown 1 sleep 0.2 "
              f"mousemove {start.x()} {start.y() + 15} sleep 0.2 mousemove {end.x()} {end.y()} "
              "sleep 0.2 mouseup 1")
    proc = subprocess.Popen(script, shell=True)
    wait(lambda: proc.poll() is not None, what="drag")
    pause_for(0.5)


@pytest.mark.skipif(not shutil.which("xdotool"), reason="needs xdotool")
def test_real_mouse_drag_reorders(win):
    win.open_sources([f("tone.mp3"), f("tone.flac"), f("clip.mov")])
    win.dock.show()
    pause_for(0.5)

    def point(row, dy=0):
        rect = win.list.visualItemRect(win.list.item(row))
        return win.list.viewport().mapToGlobal(rect.center() + QPoint(0, dy))

    drag(point(2), point(0, -6))
    names = [os.path.basename(i.source) for i in win.playlist.items]
    assert names == ["clip.mov", "tone.mp3", "tone.flac"] and win.list.count() == 3, names
    drag(point(0), point(2, 30))
    names = [os.path.basename(i.source) for i in win.playlist.items]
    assert names == ["tone.mp3", "tone.flac", "clip.mov"] and win.list.count() == 3, names


@pytest.mark.skipif(not shutil.which("xdotool"), reason="needs xdotool")
def test_real_keyboard_mouse_and_double_click(win):
    play(win, "multi.mkv")
    centre = win.video.mapToGlobal(win.video.rect().center())
    subprocess.run(f"xdotool mousemove {centre.x()} {centre.y()} click 1", shell=True)
    pause_for(0.6)
    subprocess.run(["xdotool", "key", "space"])
    wait(lambda: state(win).state == PAUSED, what="real space key")
    before = win.engine.volume
    subprocess.run(f"xdotool mousemove {centre.x()} {centre.y()} click 4", shell=True)
    wait(lambda: win.engine.volume == before + 5, what="wheel")
    subprocess.run("xdotool click --repeat 2 --delay 80 1", shell=True)
    wait(win.isFullScreen, what="double click")
    subprocess.run(["xdotool", "key", "Escape"])
    wait(lambda: not win.isFullScreen(), what="real escape")


def test_status_messages_are_readable(win):
    win.resize(1100, 640)
    win.flash("Imported 3 item(s)")
    pause_for(0.3)
    assert win.status.width() >= win.status.fontMetrics().horizontalAdvance(win.status.text())
