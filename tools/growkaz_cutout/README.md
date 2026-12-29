# GrowKaz Cutout Tales pipeline

Standalone video pipeline (separate from the Home AI app): narrated "What if you were born as..."
storybook explainers in flat-vector cutout/puppet animation. Everything is drawn in code
(Python + pycairo), piped to ffmpeg. No image assets, no GPU. Origin: `roblox-reels` plugin
skill `growkaz-cutout-tales` v1.1.0 (see LICENSE.txt). Original characters only.

## Setup (macOS)
```bash
brew install cairo pkgconf ffmpeg
cd tools/growkaz_cutout
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python run.py doctor
```

## Requirements
| Need | For | Required |
|---|---|---|
| Python 3.9+ | everything | yes |
| `pycairo`, `numpy`, `pillow` | frame drawing, SFX synth | yes |
| `ffmpeg` on PATH | encode, mix, loudness | yes |
| cairo + pkgconf (brew) | building pycairo | yes on macOS |
| Poppins Bold (`~/.fonts`) or `GROWKAZ_FONT` | brand look; falls back to a system sans | recommended |
| `kokoro-onnx`, `misaki[en]`, `soundfile` + Kokoro model files | local offline narration (`voice`) | optional (or bring your own voiceover, one WAV per paragraph) |
| `faster-whisper` | word-accurate timing (`align`); otherwise pause detection | optional |
| Music bed MP3 | ducked under voice (`mix`); credit CC-BY music | optional |
| CPU cores | `GROWKAZ_JOBS` render processes; ~30 s per 30 s 1080p on 8 cores | n/a |

Inputs you provide per video: character concept, setting, length, aspect ratio, narration script
(plain text, one paragraph per voice part). Default output 1920x1080, 30 fps, H.264, -14 LUFS.
9:16 is a re-layout (edit `W, H` in `scripts/engine.py` and re-place sets/overlays).

## Usage
```bash
python run.py demo qc                 # contact sheet out/wqc.jpg (look at it first)
python run.py demo full [music.mp3]   # 30 s western with SFX
python run.py voice script.txt --voice am_michael
python run.py align script.txt out/voice/part*.wav        # -> out/timing.json
python run.py explainer 1 qc  --timing out/timing.json     # out/qc1.jpg
python run.py explainer 1 full --timing out/timing.json    # out/part1_video.mp4
python run.py sfx                                          # out/sfx.wav
python run.py mix part1_video.mp4 final.mp4 --voice voice/part1.wav --sfx sfx.wav --music bed.mp3
```
Outputs land in `tools/growkaz_cutout/out/` (git-ignored). New explainer: copy
`examples/money_explainer.py` to `examples/<name>.py`, edit the shot list, pass `--module`.

## Layout
`scripts/engine.py` rig, sets, overlays · `render.py` parallel encode + QC sheet · `voice.py` ·
`align.py` · `sfx.py` · `mix.py` · `scene.py` western set pieces · `examples/` templates.
