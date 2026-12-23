"""Media engine: the only module that talks to libVLC.

It has no Qt dependency. All calls are made from the UI thread and state is
*polled* (never pushed from libVLC threads), which rules out the classic
libVLC callback deadlocks and keeps the interface responsive.
"""
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from . import media

IDLE, OPENING, PLAYING, PAUSED, ENDED, ERROR = "idle", "opening", "playing", "paused", "ended", "error"
MIN_RATE, MAX_RATE, MAX_VOLUME = 0.25, 4.0, 200
PAUSE_SETTLE = 0.15  # seconds
ADJUST_DEFAULTS = {"brightness": 1.0, "contrast": 1.0, "saturation": 1.0}


@dataclass(frozen=True)
class Snapshot:
    state: str = IDLE
    time: int = 0
    length: int = 0
    seekable: bool = False
    has_video: bool = False


def _text(value):
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value or "")


class Engine:
    def __init__(self, vlc_module, extra_args=(), hardware=True):
        self.vlc = vlc_module
        args = ["--no-video-title-show", "--quiet", *extra_args]
        if sys.platform.startswith("linux"):
            args.append("--no-xlib")
        self.instance = vlc_module.Instance(args)
        if self.instance is None:
            raise RuntimeError("libVLC failed to start. Reinstall 64-bit VLC.")
        self.player = self.instance.media_player_new()
        # Let Qt receive mouse and keyboard input over the video.
        self.player.video_set_mouse_input(False)
        self.player.video_set_key_input(False)
        self.hardware = hardware
        self.source = None
        self.volume, self.muted, self.rate = 100, False, 1.0
        self.adjust = dict(ADJUST_DEFAULTS)
        self.aspect, self.crop = None, None
        self.sub_delay = 0  # milliseconds, per media
        self._equalizer = None
        self._started = False
        self._pending_subs = []
        self._apply_ticks = 0
        self._seek_target, self._seek_until = None, 0.0
        self._paused_since = None
        self._stopped = False

    # ----- output window -------------------------------------------------
    def attach(self, window_id):
        if sys.platform == "win32":
            self.player.set_hwnd(window_id)
        elif sys.platform == "darwin":
            self.player.set_nsobject(window_id)
        else:
            self.player.set_xwindow(window_id)

    # ----- transport -----------------------------------------------------
    def load(self, source):
        """Open a file or URL and start playing it."""
        self.player.stop()
        self.source = None
        if media.is_url(source):
            item = self.instance.media_new_location(source)
            item.add_option(":network-caching=1500")
        else:
            item = self.instance.media_new_path(source)
        item.add_option(":avcodec-hw=any" if self.hardware else ":avcodec-hw=none")
        self.player.set_media(item)
        item.release()
        self.source = source
        self.sub_delay = 0
        self._pending_subs = []
        self._started = False
        self._stopped = False
        self._seek_target = None
        self.player.play()

    def play(self):
        if self.source is None:
            return
        state = self.player.get_state()
        if state == self.vlc.State.Paused:
            self.player.set_pause(0)
        elif state in (self.vlc.State.Ended, self.vlc.State.Error,
                       self.vlc.State.Stopped, self.vlc.State.NothingSpecial):
            self.load(self.source)

    def pause(self):
        self._paused_since = None
        self.player.set_pause(1)

    def toggle_pause(self):
        if self.player.get_state() in (self.vlc.State.Playing, self.vlc.State.Buffering,
                                       self.vlc.State.Opening):
            self.pause()
        else:
            self.play()

    def stop(self):
        self._stopped = True
        self.player.stop()
        self._started = False
        self._seek_target = None

    def seek(self, ms):
        state = self.player.get_state()
        if state not in (self.vlc.State.Playing, self.vlc.State.Paused, self.vlc.State.Buffering):
            return False
        if not self.player.is_seekable():
            return False
        length = self.player.get_length()
        ms = max(0, int(ms))
        if length > 0:
            ms = min(ms, length)
        self.player.set_time(ms)
        self._seek_target, self._seek_until = ms, time.monotonic() + 0.6
        return True

    def seek_relative(self, delta_ms):
        # Build on a pending seek so that quick repeated key presses add up.
        base = self._seek_target if self._seek_target is not None else self.player.get_time()
        return self.seek(max(0, base) + delta_ms)

    def frame_step(self):
        state = self.player.get_state()
        if state == self.vlc.State.Playing:
            self.pause()
        elif state == self.vlc.State.Paused:
            # libVLC stops stepping for good if asked before the pause has
            # settled, so ignore requests that arrive too early.
            now = time.monotonic()
            if self._paused_since is None:
                self._paused_since = now
            if now - self._paused_since >= PAUSE_SETTLE:
                self._seek_target = None
                self.player.next_frame()

    def set_rate(self, rate):
        self.rate = round(min(MAX_RATE, max(MIN_RATE, rate)), 2)
        self.player.set_rate(self.rate)

    # ----- volume --------------------------------------------------------
    def set_volume(self, volume):
        self.volume = int(min(MAX_VOLUME, max(0, volume)))
        self._apply_volume()

    def set_muted(self, muted):
        self.muted = bool(muted)
        self._apply_volume()

    def _apply_volume(self):
        # Mute is implemented as volume 0 so it behaves the same on every
        # audio backend and survives track and media changes.
        self.player.audio_set_volume(0 if self.muted else self.volume)

    # ----- polling -------------------------------------------------------
    def poll(self):
        if self.source is None:
            return Snapshot()
        states = self.vlc.State
        raw = self.player.get_state()
        state = {states.Opening: OPENING, states.Buffering: PLAYING, states.Playing: PLAYING,
                 states.Paused: PAUSED, states.Ended: ENDED, states.Error: ERROR,
                 states.NothingSpecial: OPENING}.get(raw, IDLE)
        if raw == states.Stopped and not (self._started or self._stopped):
            state = OPENING  # play() was requested but libVLC has not begun yet
        if state != PAUSED:
            self._paused_since = None
        elif self._paused_since is None:
            self._paused_since = time.monotonic()
        if state in (PLAYING, PAUSED):
            if not self._started:
                self._started = True
                self._on_started()
            elif self._apply_ticks > 0:
                # The audio output appears a moment after playback begins.
                self._apply_ticks -= 1
                self._apply_volume()
        current = max(0, self.player.get_time()) if state in (PLAYING, PAUSED) else 0
        length = max(0, self.player.get_length())
        if self._seek_target is not None and state in (PLAYING, PAUSED):
            settled = state == PLAYING and time.monotonic() > self._seek_until
            if settled:
                self._seek_target = None
            else:
                current = self._seek_target
        return Snapshot(state, current, length,
                        state in (PLAYING, PAUSED) and bool(self.player.is_seekable()),
                        state in (PLAYING, PAUSED) and self.player.has_vout() > 0)

    @property
    def started(self):
        """True once the current media actually began playing."""
        return self._started

    def _on_started(self):
        self._apply_ticks = 25
        self._apply_volume()
        self.player.set_rate(self.rate)
        self._apply_video()
        if self._equalizer is not None:
            self.player.set_equalizer(self._equalizer)
        pending, self._pending_subs = self._pending_subs, []
        for path in pending:
            self.add_subtitle(path)
        if self.sub_delay:
            self.player.video_set_spu_delay(self.sub_delay * 1000)

    def metadata(self):
        item = self.player.get_media()
        if item is None:
            return {}
        meta = self.vlc.Meta
        result = {"title": _text(item.get_meta(meta.Title)), "artist": _text(item.get_meta(meta.Artist)),
                  "album": _text(item.get_meta(meta.Album))}
        item.release()
        return result

    def subitems(self):
        """Entries of a remote playlist that libVLC expanded."""
        item = self.player.get_media()
        if item is None:
            return []
        found = []
        children = item.subitems()
        if children is not None:
            for index in range(children.count()):
                child = children.item_at_index(index)
                found.append(_text(child.get_mrl()))
                child.release()
            children.release()
        item.release()
        return found

    # ----- tracks and subtitles -------------------------------------------
    def audio_tracks(self):
        return [(i, _text(n)) for i, n in (self.player.audio_get_track_description() or [])]

    def subtitle_tracks(self):
        return [(i, _text(n)) for i, n in (self.player.video_get_spu_description() or [])]

    def audio_track(self):
        return self.player.audio_get_track()

    def subtitle_track(self):
        return self.player.video_get_spu()

    def set_audio_track(self, track_id):
        self.player.audio_set_track(track_id)
        self._apply_ticks = 10

    def set_subtitle_track(self, track_id):
        self.player.video_set_spu(track_id)

    def cycle_track(self, kind):
        """Select the next audio or subtitle track; returns its name."""
        subtitle = kind == "subtitle"
        tracks = self.subtitle_tracks() if subtitle else self.audio_tracks()
        if not subtitle:
            tracks = [t for t in tracks if t[0] != -1]
        if not tracks:
            return None
        current = self.subtitle_track() if subtitle else self.audio_track()
        ids = [t[0] for t in tracks]
        following = tracks[(ids.index(current) + 1) % len(ids) if current in ids else 0]
        (self.set_subtitle_track if subtitle else self.set_audio_track)(following[0])
        return following[1]

    def add_subtitle(self, path):
        if self.source is None:
            return False
        if not self._started:
            self._pending_subs.append(path)
            return True
        uri = Path(path).resolve().as_uri()
        return self.player.add_slave(self.vlc.MediaSlaveType.subtitle, uri, True) == 0

    def set_sub_delay(self, ms):
        """Positive values show subtitles later."""
        self.sub_delay = int(ms)
        if self._started:
            self.player.video_set_spu_delay(self.sub_delay * 1000)

    # ----- picture ---------------------------------------------------------
    def set_aspect(self, aspect=None, crop=None):
        self.aspect, self.crop = aspect, crop
        self._apply_geometry()

    def _apply_geometry(self):
        self.player.video_set_aspect_ratio(self.aspect)
        self.player.video_set_crop_geometry(self.crop)

    def set_adjust(self, name, value):
        low, high = (0.0, 3.0) if name == "saturation" else (0.0, 2.0)
        self.adjust[name] = min(high, max(low, float(value)))
        self._apply_adjust()

    def reset_adjust(self):
        self.adjust = dict(ADJUST_DEFAULTS)
        self._apply_adjust()

    def _apply_adjust(self):
        option = self.vlc.VideoAdjustOption
        active = self.adjust != ADJUST_DEFAULTS
        self.player.video_set_adjust_int(option.Enable, int(active))
        if active:
            self.player.video_set_adjust_float(option.Brightness, self.adjust["brightness"])
            self.player.video_set_adjust_float(option.Contrast, self.adjust["contrast"])
            self.player.video_set_adjust_float(option.Saturation, self.adjust["saturation"])

    def _apply_video(self):
        self._apply_geometry()
        if self.adjust != ADJUST_DEFAULTS:
            self._apply_adjust()

    # ----- equalizer -------------------------------------------------------
    def band_frequencies(self):
        count = self.vlc.libvlc_audio_equalizer_get_band_count()
        return [self.vlc.libvlc_audio_equalizer_get_band_frequency(i) for i in range(count)]

    def presets(self):
        """{name: (preamp, [band gains])} as shipped with libVLC."""
        result = {}
        for index in range(self.vlc.libvlc_audio_equalizer_get_preset_count()):
            eq = self.vlc.libvlc_audio_equalizer_new_from_preset(index)
            gains = [self.vlc.libvlc_audio_equalizer_get_amp_at_index(eq, i)
                     for i in range(len(self.band_frequencies()))]
            name = _text(self.vlc.libvlc_audio_equalizer_get_preset_name(index))
            result[name] = (self.vlc.libvlc_audio_equalizer_get_preamp(eq), gains)
            self.vlc.libvlc_audio_equalizer_release(eq)
        return result

    def set_equalizer(self, preamp=0.0, gains=None):
        """gains=None switches the equalizer off."""
        previous = self._equalizer
        if gains is None:
            self._equalizer = None
        else:
            eq = self.vlc.libvlc_audio_equalizer_new()
            self.vlc.libvlc_audio_equalizer_set_preamp(eq, float(preamp))
            for index, gain in enumerate(gains):
                self.vlc.libvlc_audio_equalizer_set_amp_at_index(eq, float(gain), index)
            self._equalizer = eq
        self.player.set_equalizer(self._equalizer)
        if previous is not None:
            self.vlc.libvlc_audio_equalizer_release(previous)

    def release(self):
        self.player.stop()
        if self._equalizer is not None:
            self.vlc.libvlc_audio_equalizer_release(self._equalizer)
            self._equalizer = None
        self.player.release()
        self.instance.release()
