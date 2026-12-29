"""Narration with Piper (already installed for Home AI Story Studio). Same output contract as voice.py.

    python3 voice_piper.py script.txt --piper /path/to/piper --model voice.onnx [--speed 1.0] [--out voice]
-> voice/part1.wav, part2.wav, ... one per blank-line-separated paragraph, sentences separated by short pauses.
"""
import argparse, os, re, subprocess, sys, tempfile, wave

ap = argparse.ArgumentParser()
ap.add_argument('script'); ap.add_argument('--piper', required=True); ap.add_argument('--model', required=True)
ap.add_argument('--speed', type=float, default=1.0); ap.add_argument('--out', default='voice')
ap.add_argument('--gap', type=float, default=0.35)
a = ap.parse_args()

paras = [p.strip() for p in re.split(r'\n\s*\n', open(a.script).read()) if p.strip()]
if not paras: sys.exit('script is empty')
os.makedirs(a.out, exist_ok=True)
for n, para in enumerate(paras, 1):
    sents = [s for s in re.split(r'(?<=[.?!”"])\s+', ' '.join(para.split())) if s]
    out = os.path.join(a.out, f'part{n}.wav'); params = None; frames = []
    with tempfile.TemporaryDirectory() as td:
        for i, s in enumerate(sents):
            f = os.path.join(td, f's{i}.wav')
            subprocess.run([a.piper, '--model', a.model, '--length_scale', str(1 / max(a.speed, 0.3)), '--output_file', f],
                           input=s.encode(), check=True, capture_output=True)
            with wave.open(f) as w:
                p = (w.getnchannels(), w.getsampwidth(), w.getframerate())
                if params is None: params = p
                frames.append(w.readframes(w.getnframes())); frames.append(b'\0' * (int(a.gap * p[2]) * p[0] * p[1]))
    with wave.open(out, 'wb') as w:
        w.setnchannels(params[0]); w.setsampwidth(params[1]); w.setframerate(params[2]); w.writeframes(b''.join(frames))
    print(f'{out}: {len(sents)} sentences')
