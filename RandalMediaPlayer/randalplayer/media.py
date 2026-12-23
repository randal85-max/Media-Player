"""File types, path/URL helpers and time formatting. No Qt, no VLC."""
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

VIDEO_EXT = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".webm", ".wmv", ".flv", ".mpg", ".mpeg",
             ".ts", ".m2ts", ".mts", ".3gp", ".ogv", ".vob", ".divx", ".asf", ".rm", ".rmvb", ".f4v"}
AUDIO_EXT = {".mp3", ".flac", ".wav", ".aac", ".m4a", ".ogg", ".oga", ".opus", ".wma", ".aiff",
             ".aif", ".alac", ".ape", ".mka", ".ac3", ".dts", ".amr", ".mid", ".wv"}
MEDIA_EXT = VIDEO_EXT | AUDIO_EXT
PLAYLIST_EXT = {".m3u", ".m3u8"}
SUBTITLE_EXT = {".srt", ".vtt", ".ass", ".ssa", ".sub"}
STREAM_SCHEMES = {"http", "https", "rtsp", "rtmp", "rtp", "udp", "mms", "mmsh", "ftp", "sftp", "srt"}


def is_url(text):
    """True for network URLs. Windows drive letters ('C:\\x') are not URLs."""
    match = re.match(r"^([a-zA-Z][a-zA-Z0-9+.\-]+)://", text.strip())
    return bool(match) and match.group(1).lower() in STREAM_SCHEMES


def file_uri_to_path(uri):
    parsed = urlparse(uri)
    path = url2pathname(parsed.path)
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        path = "//" + unquote(parsed.netloc) + path  # UNC share
    return path


def extension(source):
    path = urlparse(source).path if is_url(source) else source
    return os.path.splitext(path)[1].lower()


def display_name(source):
    if is_url(source):
        parsed = urlparse(source)
        tail = unquote(parsed.path.rstrip("/").rsplit("/", 1)[-1])
        host = parsed.hostname or source  # hostname never includes user:password
        return f"{tail} ({host})" if tail else host
    return os.path.basename(source) or source


def natural_key(text):
    return [(0, int(p)) if p.isdecimal() else (1, p.casefold()) for p in re.split(r"(\d+)", text) if p]


def scan_folder(folder):
    """All playable media below a folder, in natural (episode 2 before 10) order."""
    found = []
    for root, dirs, files in os.walk(folder):
        dirs.sort(key=natural_key)
        for name in sorted(files, key=natural_key):
            if not name.startswith(".") and Path(name).suffix.lower() in MEDIA_EXT:
                found.append(os.path.join(root, name))
    return found


def format_time(ms):
    total = max(0, int(ms or 0)) // 1000
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def parse_time(text):
    """'90', '1:30' or '1:02:03' -> milliseconds, or None if not valid."""
    parts = text.strip().split(":")
    if not 1 <= len(parts) <= 3 or not all(p.strip().isdecimal() for p in parts):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds * 1000
