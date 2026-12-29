"""Local narration with Kokoro (no cloud, no espeak needed).

    python3 voice.py script.txt [--voice am_michael] [--speed 1.0] [--out voice]
-> voice/part1.wav, voice/part2.wav, ... one per paragraph (blank-line separated), ready for align.py.

Needs: pip install kokoro-onnx misaki[en] soundfile, plus the two model files in ./models or $KOKORO_DIR:
  kokoro-v1.0.onnx (or kokoro-v1.0.int8.onnx) and voices-v1.0.bin
  from https://github.com/thewh1teagle/kokoro-onnx/releases
Voices: am_michael, am_adam, am_onyx (male), af_heart, af_bella, af_nicole (female), bm_george, bf_emma (British).
Text goes through misaki's English G2P so it works on hosts where espeak-ng is broken.
"""
import argparse, os, re, sys
import numpy as np, soundfile as sf

ap = argparse.ArgumentParser()
ap.add_argument('script'); ap.add_argument('--voice', default='am_michael'); ap.add_argument('--speed', type=float, default=1.0)
ap.add_argument('--out', default='voice'); ap.add_argument('--gap', type=float, default=0.35, help='pause between sentences, s')
a = ap.parse_args()

from kokoro_onnx import Kokoro
from misaki import en

d = os.environ.get('KOKORO_DIR', 'models')
model = next((os.path.join(d, f) for f in ('kokoro-v1.0.onnx', 'kokoro-v1.0.int8.onnx') if os.path.exists(os.path.join(d, f))), None)
if not model or not os.path.exists(os.path.join(d, 'voices-v1.0.bin')):
    sys.exit(f'Kokoro model files not found in {d}/ (set KOKORO_DIR). See the docstring for the download link.')
k = Kokoro(model, os.path.join(d, 'voices-v1.0.bin'))
g2p = en.G2P(trf=False, british=a.voice.startswith('b'), fallback=None)

paras = [p.strip() for p in re.split(r'\n\s*\n', open(a.script).read()) if p.strip()]
os.makedirs(a.out, exist_ok=True)
for n, para in enumerate(paras, 1):
    sents = [s for s in re.split(r'(?<=[.?!”"])\s+', ' '.join(para.split())) if s]
    out, sr = [], 24000
    for s in sents:
        ph = g2p(s)[0].replace('❓', '')
        x, sr = k.create(ph, voice=a.voice, speed=a.speed, is_phonemes=True)
        out += [np.asarray(x, np.float32), np.zeros(int(a.gap * sr), np.float32)]
    y = np.concatenate(out); y = y / max(1e-6, np.abs(y).max()) * 0.9
    p = os.path.join(a.out, f'part{n}.wav'); sf.write(p, y, sr)
    print(f'{p}: {len(sents)} sentences, {len(y)/sr:.1f}s')
