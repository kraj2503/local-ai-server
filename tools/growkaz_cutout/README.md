# GrowKaz Cutout Tales pipeline (runs on the Dell)

Standalone video pipeline (separate from the Home AI app): narrated "What if you were born as..."
storybook explainers in flat-vector cutout/puppet animation. Everything is drawn in code
(Python + pycairo), piped to ffmpeg. No image assets, no GPU. Origin: `roblox-reels` plugin
skill `growkaz-cutout-tales` v1.1.0 (see LICENSE.txt). Original characters only.

## Where it runs
On the Dell ("chip"), driven by Home AI's **Cutout Tales** section (`app/cutout_tales/`,
`/pwa/cutout-tales/*`). All generation happens there; nothing is rendered on the Mac. The Mac is only for
editing code.

## Setup on the Dell (once)
```bash
cd /home/raj/Desktop/local-ai-server/tools/growkaz_cutout
./setup_dell.sh        # sudo apt: libcairo2-dev pkg-config python3-dev ffmpeg (+ Poppins if packaged); venv; pip; doctor
```
Then restart the service so the new routes load:
`sudo systemctl restart local-ai-server && journalctl -u local-ai-server -n 20 --no-pager`

Settings (env / `.env`, all optional): `CUTOUT_TALES_OUTPUT_DIR` (default `/home/raj/homeai-cutout-tales/jobs`),
`CUTOUT_TALES_VOICE_ENGINE` (`piper` default, reuses the Story Studio Piper voice; or `kokoro` with
`CUTOUT_TALES_KOKORO_DIR`), `CUTOUT_TALES_LLM_MODEL` (default `qwen3:8b` via local Ollama),
`CUTOUT_TALES_MUSIC_PATH` (royalty-free MP3 bed), `CUTOUT_TALES_PYTHON`.

## Requirements
| Need | For | Required |
|---|---|---|
| Python 3.9+ and a venv in `tools/growkaz_cutout/.venv` | everything | yes |
| `pycairo`, `numpy`, `pillow` | frame drawing, SFX synth | yes |
| `libcairo2-dev`, `pkg-config`, `python3-dev` (apt) | building pycairo | yes (needs sudo once) |
| `ffmpeg` / `ffprobe` | encode, mix, loudness, concat | yes |
| Piper + voice model (already installed for Story Studio) | narration | yes, unless using Kokoro |
| Ollama with `qwen3:8b` (already installed) | AI shot planning; falls back to simple shots | optional |
| Poppins Bold or `GROWKAZ_FONT` | brand look; else a fallback sans | recommended |
| `kokoro-onnx`, `misaki[en]`, `soundfile` + model files | alternative narration voice | optional |
| `faster-whisper` | word-accurate timing; else pause detection | optional |
| Music MP3 | bed ducked under the voice (credit CC-BY music) | optional |
| CPU / time | renders at low priority on half the cores, one video at a time; measured on the Dell: about 1.9 s of render per second of video on 6 cores, so a 2 min video renders in about 4 min plus narration and planning | n/a |

Per video you provide: a title and a narration script (blank line between paragraphs). The planner picks sets, moods,
characters and overlays from the cast in `scripts/engine.py`; shots are cut on sentences. Output: 1920x1080, 30 fps,
H.264, -14 LUFS. 9:16 is a re-layout (edit `W, H` in `scripts/engine.py` and re-place sets/overlays).
Original characters only: never draw characters from games, films or TV.

## How a job runs
`script.txt` -> `voice_piper.py` (WAV per paragraph) -> `align.py` (`timing.json`) -> planner
(`app/cutout_tales/spec_builder.py`, `spec.json`) -> `spec_explainer.py` (QC sheet, then video per part) ->
`sfx.py` -> concat + `mix.py` -> `final.mp4`. Files live in `<output_dir>/<job_id>/` with `job.json` and `log.txt`.

## Command line (on the Dell; the web section uses the same scripts)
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
