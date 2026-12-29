#!/usr/bin/env python3
"""GrowKaz cutout-tales pipeline: one entry point. Standalone; does not import the Home AI app.

  python run.py doctor                       check python deps, ffmpeg, font, optional voice stack
  python run.py demo [qc|full] [music.mp3]   30 s western example (no voiceover needed)
  python run.py explainer PART [qc|full]     narrated explainer; needs timing.json (default: sample)
  python run.py voice script.txt [--voice am_michael]   narration WAV per paragraph (needs kokoro)
  python run.py align script.txt voice/part*.wav        timing.json
  python run.py sfx [shotmodule.py]          sfx.wav from a shot module's overlay events
  python run.py mix VIDEO OUT --voice V --sfx S --music M

Outputs go to ./out (override with GROWKAZ_OUT). Custom explainers: copy
examples/money_explainer.py to examples/<name>.py and pass --module examples/<name>.py.
"""
import argparse, importlib.util, os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("GROWKAZ_OUT", os.path.join(HERE, "out"))
PY = sys.executable
SAMPLE_TIMING = os.path.join(HERE, "examples", "sample_timing.json")


def sh(cmd, env=None):
    os.makedirs(OUT, exist_ok=True)
    e = dict(os.environ, **(env or {}))
    print("+", " ".join(cmd))
    return subprocess.call(cmd, cwd=OUT, env=e)


def doctor():
    ok = True
    def row(name, good, note=""):
        nonlocal ok
        print(f"  [{'ok' if good else 'MISSING'}] {name} {note}")
        return good
    print("Required:")
    ok &= row("python >= 3.9", sys.version_info >= (3, 9), sys.version.split()[0])
    for mod in ("cairo", "numpy", "PIL"):
        ok &= row(mod, importlib.util.find_spec(mod) is not None)
    ok &= row("ffmpeg", shutil.which("ffmpeg") is not None)
    print("Optional:")
    for mod, why in (("kokoro_onnx", "voice.py narration"), ("misaki", "voice.py"), ("soundfile", "voice.py"),
                     ("faster_whisper", "align.py word timing")):
        row(mod, importlib.util.find_spec(mod) is not None, f"({why})")
    fonts = subprocess.run(["fc-list"], capture_output=True, text=True).stdout if shutil.which("fc-list") else ""
    row("Poppins font", "poppins" in fonts.lower() or bool(os.environ.get("GROWKAZ_FONT")),
        "(else falls back to a system sans; set GROWKAZ_FONT)")
    print("Ready." if ok else "Install the missing required items (see README.md).")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor")
    d = sub.add_parser("demo"); d.add_argument("mode", nargs="?", default="qc"); d.add_argument("music", nargs="?")
    e = sub.add_parser("explainer"); e.add_argument("part", type=int); e.add_argument("mode", nargs="?", default="qc")
    e.add_argument("--timing", default=SAMPLE_TIMING); e.add_argument("--module", default=os.path.join(HERE, "examples", "money_explainer.py"))
    for name in ("voice", "align", "sfx", "mix"):
        p = sub.add_parser(name); p.add_argument("args", nargs=argparse.REMAINDER)
    a = ap.parse_args()

    if a.cmd == "doctor": return doctor()
    if a.cmd == "demo":
        return sh([PY, os.path.join(HERE, "examples", "dustwater_western.py"), a.mode] + ([os.path.abspath(a.music)] if a.music else []))
    if a.cmd == "explainer":
        return sh([PY, os.path.abspath(a.module), str(a.part), a.mode], env={"TIMING": os.path.abspath(a.timing)})
    if a.cmd == "sfx":
        mod = os.path.abspath(a.args[0]) if a.args else os.path.join(HERE, "examples", "money_explainer.py")
        return sh([PY, os.path.join(HERE, "scripts", "sfx.py"), mod], env={"TIMING": os.environ.get("TIMING", SAMPLE_TIMING)})
    # voice / align / mix: pass through; make input paths absolute
    args = [os.path.abspath(x) if os.path.exists(x) else x for x in a.args]
    return sh([PY, os.path.join(HERE, "scripts", f"{a.cmd}.py")] + args)


if __name__ == "__main__":
    sys.exit(main())
