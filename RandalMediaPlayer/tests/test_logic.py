"""Pure logic tests (no display or VLC needed)."""
import os
import random

import pytest

from randalplayer import media
from randalplayer.playlist import (REPEAT_ALL, REPEAT_ONE, Item, Playlist, is_hls_manifest,
                                   load_m3u, save_m3u)


def make(n, **kw):
    p = Playlist(random.Random(kw.get("seed", 1)))
    p.add([Item(f"/m/{i}.mp3") for i in range(n)])
    return p


def test_urls_and_names():
    assert media.is_url("rtsp://host/stream") and media.is_url("HTTPS://x/y.m3u8")
    assert not media.is_url("C:\\video.mp4") and not media.is_url("/a/b.mp4") and not media.is_url("x.mp4")
    assert "secret" not in media.display_name("rtsp://user:secret@cam.local/live")
    assert media.extension("http://a/b/c.M3U8?token=1") == ".m3u8"


def test_time():
    assert media.format_time(0) == "00:00" and media.format_time(3723000) == "1:02:03"
    assert media.format_time(-5) == "00:00"
    assert media.parse_time("90") == 90000 and media.parse_time("1:02:03") == 3723000
    for bad in ("", "a", "1:2:3:4", "-3", "1.5", "²"):
        assert media.parse_time(bad) is None


def test_scan_folder_natural_order(tmp_path):
    (tmp_path / "s").mkdir()
    for name in ("ep10.mkv", "ep2.mkv", ".hidden.mp4", "notes.txt", "s/a.mp3", "²x.mp3"):
        (tmp_path / name).write_bytes(b"x")
    found = [os.path.relpath(p, tmp_path) for p in media.scan_folder(tmp_path)]
    assert found.index("ep2.mkv") < found.index("ep10.mkv")
    assert os.path.join("s", "a.mp3") in found and ".hidden.mp4" not in found and "notes.txt" not in found


def test_sequential_and_repeat():
    p = make(3)
    a, b, c = p.items
    assert [p.step(), p.step(), p.step()] == [a, b, c]
    assert p.step() is None and p.current is c
    p.repeat = REPEAT_ALL
    assert p.step() is a
    assert p.step(-1) is c
    p.repeat = REPEAT_ONE
    assert p.step(auto=True) is c
    assert p.step() is a  # manual Next leaves repeat-one


def test_remove_current_and_neighbours():
    p = make(5)
    i = list(p.items)
    p.select(i[2])
    p.remove([i[2]])
    assert p.step() is i[3]
    p.select(i[3])
    p.remove([i[3]])
    p.remove([i[0]])          # removal before the gap
    assert p.step() is i[4]
    p.select(i[4])
    p.remove([i[4]])
    assert p.step() is None and p.step(-1) is i[1]


def test_insert_before_gap_keeps_position():
    p = make(3)
    a, b, c = p.items
    p.select(b)
    p.remove([b])
    p.add([Item("/new.mp3")], 0)
    assert p.step() is c


def test_shuffle_plays_each_once_and_survives_edits():
    p = make(20)
    p.select(p.items[5])
    first = p.current
    p.set_shuffle(True)
    seen = [first] + [p.step() for _ in range(19)]
    assert len({id(x) for x in seen}) == 20 and p.step() is None
    p.repeat = REPEAT_ALL
    last = p.current
    assert p.step() is not last
    p.reorder(list(reversed(p.items)))
    p.remove([p.items[0]])
    p.add([Item("/z.mp3")])
    assert sorted(map(id, p._order)) == sorted(map(id, p.items))


def test_randomised_operations_never_break():
    rng = random.Random(7)
    p = Playlist(rng)
    for _ in range(20000):
        op = rng.randrange(8)
        if op == 0:
            p.add([Item("/x.mp3") for _ in range(rng.randrange(3))], rng.randrange(len(p) + 1))
        elif op == 1 and p.items:
            p.remove(rng.sample(p.items, rng.randrange(1, min(4, len(p) + 1))))
        elif op == 2:
            p.set_shuffle(not p.shuffle)
        elif op == 3:
            p.repeat = rng.choice(["off", "all", "one"])
        elif op in (4, 5):
            got = p.step(1 if op == 4 else -1, auto=rng.random() < .5)
            assert got is None or got in p.items
        elif op == 6 and p.items:
            p.select(rng.choice(p.items))
        elif op == 7:
            p.reorder(rng.sample(p.items, len(p)))
        assert p.current is None or p.current in p.items
        if p.shuffle:
            assert sorted(map(id, p._order)) == sorted(map(id, p.items))
        if p._gap is not None:
            assert 0 <= p._gap <= len(p)


def test_m3u_roundtrip(tmp_path):
    (tmp_path / "Music").mkdir()
    song = tmp_path / "Music" / "गाना #1.mp3"
    song.write_bytes(b"x")
    items = [Item(str(song), "My, Song", 61500), Item("http://h/live.m3u8", "Live"),
             Item(str(tmp_path / "#hash.mp3"))]
    out = tmp_path / "list.m3u8"
    save_m3u(out, items)
    back = load_m3u(out)
    assert [i.source for i in back] == [i.source for i in items]
    assert back[0].title == "My, Song" and back[0].duration == 62000


def test_m3u_tolerates_junk(tmp_path):
    out = tmp_path / "w.m3u"
    lines = ["\ufeff#EXTM3U", "#EXTINF:abc,T", "sub\\caf\u00e9.mp3", "",
             "#EXTINF:inf,U", "file:///tmp/a%20b.mp3", ""]
    out.write_bytes("\r\n".join(lines).encode())
    a, b = load_m3u(out)
    assert a.source == str(tmp_path / "sub" / "café.mp3")
    assert a.duration == 0 and b.source.endswith(os.path.normpath("/tmp/a b.mp3"))
    out.write_bytes("caf\xe9.mp3\n".encode("cp1252"))
    assert load_m3u(out)[0].title == "café.mp3"


def test_hls_detection(tmp_path):
    (tmp_path / "a.m3u8").write_text("#EXTM3U\n#EXT-X-VERSION:3\n")
    (tmp_path / "b.m3u8").write_text("#EXTM3U\nx.mp3\n")
    assert is_hls_manifest(tmp_path / "a.m3u8") and not is_hls_manifest(tmp_path / "b.m3u8")


def test_reorder_rejects_other_items():
    with pytest.raises(ValueError):
        make(2).reorder([Item("/q.mp3")])


def test_file_uri_and_dropped_path(tmp_path):
    target = tmp_path / "a b #é.mp3"
    assert os.path.normpath(media.file_uri_to_path(target.as_uri())) == str(target)
