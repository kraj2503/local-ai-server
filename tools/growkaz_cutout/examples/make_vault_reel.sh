#!/usr/bin/env bash
# Full pipeline for the multi-voice "The Vault" reel. Run on the Dell:  KOKORO_DIR=~/kokoro-models ./make_vault_reel.sh [outdir]
set -euo pipefail
T="$(cd "$(dirname "$0")/.." && pwd)"; PY="$T/.venv/bin/python"; OUT="${1:-$HOME/ct-reel2}"; mkdir -p "$OUT"; cd "$OUT"
export TIMING=timing.json WORDS=words.json
$PY "$T/scripts/voice_cast.py" "$T/examples/vault_story.json"
DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 voice.wav)
read CREAK HEART DROP < <($PY - <<'PY'
import json
w=json.load(open('words.json')); L=json.load(open('timing.json'))[0]
creak=next(x['t0'] for x in w if x['w'].lower().startswith('creaked'))
print(round(creak,2), round(L[6]['t0'],2), round(L[9]['t0'],2))
PY
)
$PY "$T/scripts/music_bed.py" --duration "$DUR" --out bed.wav --cues cues.wav --heart "$HEART" --creak "$CREAK" --riser "$(echo "$DROP - 2.2" | bc)" --drop "$DROP"
nice $PY "$T/examples/reel_maya.py" full
$PY "$T/scripts/sfx.py" "$T/examples/reel_maya.py" | tail -1
ffmpeg -y -v error -i sfx.wav -i cues.wav -filter_complex "amix=inputs=2:normalize=0" sfx_all.wav
$PY "$T/scripts/mix.py" reel_video.mp4 the_vault_reel_v2.mp4 --voice voice.wav --sfx sfx_all.wav --music bed.wav --music-db -11
ffprobe -v error -show_entries stream=codec_name,width,height,duration -of compact the_vault_reel_v2.mp4
