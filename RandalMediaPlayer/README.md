# Randal Media Player

**Developed by CA Randal Rodrigues**

A lightweight dark-mode media player built with Python, PyQt6 and libVLC.

## Run the EXE (Windows 10/11, 64-bit)
1. Install the free **64-bit VLC media player** from videolan.org (the app uses its playback engine).
   Not needed if the EXE was built with VLC packed inside.
2. Double-click `RandalMediaPlayer.exe`.

The EXE is not code-signed, so Windows SmartScreen may show "Windows protected your PC".
Choose *More info* then *Run anyway*.

## Run from the .py source
    pip install -r requirements.txt
    python run.py [files, folders or URLs]
Linux also needs `vlc`; macOS needs VLC.app. On Wayland the app runs through XWayland.

## Build the EXE yourself (self-contained)
Install 64-bit Python and 64-bit VLC on a Windows PC, then double-click `build_exe.bat`.
The VLC engine is packed into `dist\RandalMediaPlayer.exe`, so other PCs need no VLC.
If you share that EXE, VLC's LGPL/GPL licence terms apply (PyQt6 is GPL too).

## Features
* Play, pause, stop, frame step, seek bar with hover time, volume up to 200 %, speed 0.25x to 4x
* Playlist: drag and drop files or folders, reorder, shuffle, repeat off/all/one, M3U/M3U8
* Audio and subtitle track switching, external .srt/.vtt/.ass, subtitle delay
* Aspect ratio (Fit, 16:9, 4:3, Crop), brightness/contrast/saturation, 10-band equalizer
* HTTP, HLS, RTSP and other network streams
* Fullscreen with auto-hiding controls, always-on-top mini player, hardware decoding

## Keyboard (F1 shows this inside the app)
| Key | Action |
|---|---|
| Space / S / E | play-pause / stop / next frame |
| Left, Right | seek 5 s (Shift 10 s, Ctrl 60 s) |
| Up, Down / M | volume / mute |
| F, Esc | fullscreen, leave |
| N, P / R / L | next, previous / shuffle / repeat |
| [ ] = | slower, faster, normal |
| V, B, A | subtitle track, audio track, aspect |
| G, H, J | subtitle delay -50 ms, +50 ms, reset |
| Ctrl+O, F, N, T, L, E, H, U | open file, folder, stream, jump, playlist, effects, mini, subtitle |

## Layout
    run.py                    entry point
    randalplayer/engine.py    libVLC wrapper (no Qt)
    randalplayer/playlist.py  queue, shuffle, repeat, M3U (no Qt)
    randalplayer/mainwindow.py, widgets.py, dialogs.py   interface
    tests/                    automated tests

## Tests
    pytest tests/test_logic.py
    RMP_MEDIA=/path/to/sample/media pytest tests       (see tests/make_media.sh)
