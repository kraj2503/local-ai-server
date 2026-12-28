#!/usr/bin/env bash
set -euo pipefail

ROOT="/tmp/homeai-cinematic-test"
FPS=24
mkdir -p "$ROOT"
: > "$ROOT/concat.txt"

for shot in 001 002 003 004; do
  ffmpeg -y -loglevel error \
    -framerate "$FPS" -start_number 1 \
    -i "$ROOT/frames/shot_${shot}/frame_%06d.png" \
    -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p \
    -movflags +faststart "$ROOT/shot_${shot}.mp4"
  printf "file '%s/shot_%s.mp4'\n" "$ROOT" "$shot" >> "$ROOT/concat.txt"
done

ffmpeg -y -loglevel error -f concat -safe 0 -i "$ROOT/concat.txt" \
  -c copy -movflags +faststart "$ROOT/observatory_door_cinematic_test.mp4"

echo "Created: $ROOT/observatory_door_cinematic_test.mp4"
