#!/bin/sh
# Creates the sample files used by test_app.py (needs ffmpeg). Usage: sh make_media.sh OUTPUT_DIR
set -e
mkdir -p "$1" && cd "$1"
printf '1\n00:00:00,500 --> 00:00:08,000\nHELLO SUBTITLE ONE\n' > s1.srt
printf '1\n00:00:00,500 --> 00:00:08,000\nSECOND SUBTITLE\n' > s2.srt
V="-f lavfi -i testsrc=size=640x360:rate=25:duration=12"
A="-f lavfi -i sine=frequency=440:duration=12"
A2="-f lavfi -i sine=frequency=880:duration=12"
X="-c:v libx264 -pix_fmt yuv420p -c:a aac"
ffmpeg -v error -y $V $A $A2 -i s1.srt -i s2.srt -map 0 -map 1 -map 2 -map 3 -map 4 $X -c:s srt multi.mkv
ffmpeg -v error -y $V $A $X "clip ünïcode #1.mp4"
ffmpeg -v error -y $V $A -c:v mpeg4 -c:a mp3 clip.avi
ffmpeg -v error -y $V $A -c:v libvpx-vp9 -deadline realtime -cpu-used 8 -c:a libopus clip.webm
ffmpeg -v error -y $V $A $X clip.mov
ffmpeg -v error -y $A -metadata title=MyTitle -metadata artist=MyArtist tone.flac
ffmpeg -v error -y $A tone.mp3
ffmpeg -v error -y -f lavfi -i sine=duration=2 short.wav
ffmpeg -v error -y $V $A $X -f hls -hls_time 3 -hls_playlist_type vod hls.m3u8
head -c 5000 /dev/urandom > corrupt.mp4
cp s1.srt ext.srt
ffmpeg -v error -y -i s1.srt ext.ass
ffmpeg -v error -y -i s1.srt ext.vtt
