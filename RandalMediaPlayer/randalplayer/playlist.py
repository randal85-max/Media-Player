"""Playlist model (queue, shuffle, repeat) and M3U import/export. Pure Python."""
import os
import random
from dataclasses import dataclass
from pathlib import Path

from . import media

REPEAT_OFF, REPEAT_ALL, REPEAT_ONE = "off", "all", "one"
REPEAT_MODES = (REPEAT_OFF, REPEAT_ALL, REPEAT_ONE)


@dataclass(eq=False)  # identity comparison: the same file may be queued twice
class Item:
    source: str
    title: str = ""
    duration: int = 0  # milliseconds, 0 = unknown
    subtitles: tuple = ()  # external subtitle files loaded for this entry
    sub_delay: int = 0

    def __post_init__(self):
        if not self.title:
            self.title = media.display_name(self.source)


class Playlist:
    def __init__(self, rng=None):
        self.items = []
        self.current = None
        self.repeat = REPEAT_OFF
        self.shuffle = False
        self._rng = rng or random.Random()
        self._order = []   # shuffle play order (same objects as items)
        self._gap = None   # position to resume from after the current item is removed

    def __len__(self):
        return len(self.items)

    def _sequence(self):
        return self._order if self.shuffle else self.items

    def index_of(self, item):
        return next((i for i, it in enumerate(self.items) if it is item), -1)

    def add(self, new_items, position=None):
        new_items = list(new_items)
        if position is None or not 0 <= position <= len(self.items):
            position = len(self.items)
        if not self.shuffle and self.current is None and self._gap is not None and position < self._gap:
            self._gap += len(new_items)
        self.items[position:position] = new_items
        if self.shuffle:
            start = self._cursor() + 1 if self.current is not None else (self._gap or 0)
            for item in new_items:
                self._order.insert(self._rng.randint(start, len(self._order)), item)
        return new_items

    def _cursor(self):
        return next((i for i, it in enumerate(self._sequence()) if it is self.current), -1)

    def remove(self, doomed):
        doomed_ids = {id(it) for it in doomed}
        if self.current is not None and id(self.current) in doomed_ids:
            position = self._cursor()
            self._gap = sum(1 for it in self._sequence()[:position] if id(it) not in doomed_ids)
            self.current = None
        elif self._gap is not None:
            self._gap -= sum(1 for it in self._sequence()[:self._gap] if id(it) in doomed_ids)
        self.items = [it for it in self.items if id(it) not in doomed_ids]
        self._order = [it for it in self._order if id(it) not in doomed_ids]

    def clear(self):
        self.items, self._order, self.current, self._gap = [], [], None, None

    def reorder(self, new_items):
        """Apply a drag-and-drop order. Must contain exactly the same objects."""
        if sorted(map(id, new_items)) != sorted(map(id, self.items)):
            raise ValueError("reorder must keep the same items")
        self.items = list(new_items)
        if not self.shuffle:
            self._gap = None

    def set_shuffle(self, enabled):
        if enabled == self.shuffle:
            return
        self.shuffle = enabled
        self._gap = None
        if enabled:
            self._reshuffle(first=self.current)
        else:
            self._order = []

    def _reshuffle(self, first=None, avoid_first=None):
        rest = [it for it in self.items if it is not first]
        self._rng.shuffle(rest)
        if first is not None:
            rest.insert(0, first)
        elif avoid_first is not None and len(rest) > 1 and rest[0] is avoid_first:
            rest.append(rest.pop(0))
        self._order = rest

    def select(self, item):
        """User picked this item explicitly."""
        self.current, self._gap = item, None

    def step(self, direction=1, auto=False):
        """Move to the next (+1) or previous (-1) item and return it, or None at the end.

        auto=True means the current media finished by itself, which honours repeat-one.
        """
        if not self.items:
            return None
        if auto and self.repeat == REPEAT_ONE and self.current is not None:
            return self.current
        sequence = self._sequence()
        if self.current is not None:
            target = self._cursor() + direction
        elif self._gap is not None:
            target = self._gap if direction > 0 else self._gap - 1
        else:
            target = 0 if direction > 0 else len(sequence) - 1
        if not 0 <= target < len(sequence):
            # A manual Next/Previous wraps in any repeat mode except off.
            if self.repeat == REPEAT_OFF:
                return None
            if self.shuffle and direction > 0:
                self._reshuffle(avoid_first=self.current)
                sequence = self._order
            target %= len(sequence)
        self.current, self._gap = sequence[target], None
        return self.current


def _read_text(path):
    data = Path(path).read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def is_hls_manifest(path):
    """A local .m3u8 that is a streaming manifest (play it, do not expand it)."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(8192)
    except OSError:
        return False
    return b"#EXT-X-" in head


def load_m3u(path):
    base = os.path.dirname(os.path.abspath(path))
    items, title, duration = [], "", 0
    for raw in _read_text(path).splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if line.upper().startswith("#EXTINF:"):
                info, _, title = line[8:].partition(",")
                try:
                    duration = max(0, int(float(info.split()[0]) * 1000))
                except (ValueError, IndexError, OverflowError):
                    duration = 0
            continue
        if media.is_url(line):
            source = line
        else:
            if line.lower().startswith("file:"):
                source = media.file_uri_to_path(line)
            else:
                source = line
            if os.sep == "/" and "\\" in source and not os.path.exists(os.path.join(base, source)):
                source = source.replace("\\", "/")
            source = os.path.normpath(os.path.join(base, os.path.expanduser(source)))
        items.append(Item(source, title.strip(), duration))
        title, duration = "", 0
    return items


def save_m3u(path, items):
    base = os.path.dirname(os.path.abspath(path))
    lines = ["#EXTM3U"]
    for item in items:
        seconds = round(item.duration / 1000) if item.duration else -1
        title = " ".join(item.title.split())
        source = item.source
        if not media.is_url(source):
            source = os.path.abspath(source)
            try:
                if os.path.commonpath([base, source]) == base:
                    source = os.path.relpath(source, base)
            except ValueError:
                pass  # different Windows drive
            if source.startswith("#"):
                source = os.path.join(".", source)
        lines.append(f"#EXTINF:{seconds},{title}")
        lines.append(source)
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
