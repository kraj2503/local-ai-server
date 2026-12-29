"""Multi-voice narration from a cast script: one Kokoro voice per character, exact line timings, word timings.

    python3 voice_cast.py story.json [--out dir]
story.json: {"cast": {"N": {"voice": "bm_george", "speed": 0.95}, "MAYA": {...}},
             "lines": [{"who": "N", "text": "...", "gap": 0.3}, ...],      # gap = pause after the line (default 0.3 s)
             "lead_in": 0.3, "tail": 1.5}                                   # silence before the first and after the last line
Writes  dir/voice.wav  dir/timing.json ([[{t0,t1,text,who}]] one 'part', same shape as align.py)  dir/words.json
([{w,t0,t1,line,who}] from faster-whisper when installed, otherwise proportional to letters).
Needs kokoro-onnx + soundfile, and the model files in $KOKORO_DIR (kokoro-v1.0.onnx, voices-v1.0.bin).
Voices: af_heart af_bella af_nicole af_sarah (F), am_adam am_michael am_onyx (M), bf_emma (UK F), bm_george bm_lewis (UK M).
"""
import argparse, json, os, re, sys
import numpy as np, soundfile as sf

ap = argparse.ArgumentParser(); ap.add_argument('story'); ap.add_argument('--out', default='.')
a = ap.parse_args()
story = json.load(open(a.story)); os.makedirs(a.out, exist_ok=True)
d = os.environ.get('KOKORO_DIR', 'models')
model = next((os.path.join(d, f) for f in ('kokoro-v1.0.onnx', 'kokoro-v1.0.int8.onnx') if os.path.exists(os.path.join(d, f))), None)
if not model or not os.path.exists(os.path.join(d, 'voices-v1.0.bin')): sys.exit(f'Kokoro model files not found in {d} (set KOKORO_DIR)')
from kokoro_onnx import Kokoro
k = Kokoro(model, os.path.join(d, 'voices-v1.0.bin'))
SR = 24000


def trim(x, thr=0.01, keep=0.04):
    idx = np.where(np.abs(x) > thr)[0]
    if not len(idx): return x
    return x[max(0, idx[0] - int(keep * SR)): idx[-1] + int(keep * SR)]


try:
    from faster_whisper import WhisperModel
    whisper = WhisperModel(os.environ.get('WHISPER_MODEL', 'base.en'), device='cpu', compute_type='int8')
except Exception as e:  # noqa: BLE001
    print('faster-whisper unavailable, word times will be proportional:', e); whisper = None


def word_times(x, text, dur):
    sw = text.split(); rw = []
    if whisper:
        try:  # pass 16 kHz samples directly (avoids PyAV file decoding)
            x16 = np.interp(np.linspace(0, len(x) - 1, int(len(x) * 16000 / SR)), np.arange(len(x)), x).astype(np.float32)
            segs, _ = whisper.transcribe(x16, word_timestamps=True, language='en')
            rw = [w for s in segs for w in s.words]
        except Exception as e:  # noqa: BLE001
            print('whisper failed, proportional word times:', e)
        if rw:
            out = []
            for i, w in enumerate(sw):
                a_ = rw[min(len(rw) - 1, round(i * len(rw) / len(sw)))]; b_ = rw[min(len(rw) - 1, max(0, round((i + 1) * len(rw) / len(sw)) - 1))]
                out.append([w, a_.start, max(b_.end, a_.start + 0.12)])
            for i in range(len(out) - 1): out[i][2] = min(out[i][2], out[i + 1][1]) if out[i][2] > out[i + 1][1] else out[i][2]
            return out
    tot = sum(len(re.sub(r'\W', '', w)) + 1 for w in sw); t = 0.0; out = []
    for w in sw:
        n = (len(re.sub(r'\W', '', w)) + 1) / tot * dur; out.append([w, t, t + n]); t += n
    return out


track = [np.zeros(int(story.get('lead_in', 0.3) * SR), np.float32)]; t = story.get('lead_in', 0.3)
timing, words = [], []
for i, ln in enumerate(story['lines']):
    c = story['cast'][ln['who']]
    x, sr = k.create(ln['text'], voice=c['voice'], speed=c.get('speed', 1.0) * ln.get('speed', 1.0), lang='en-us')
    assert sr == SR
    x = trim(np.asarray(x, np.float32)); rms = float(np.sqrt(np.mean(x ** 2))) or 1e-6
    x = np.clip(x * (0.085 / rms) * c.get('gain', 1.0), -0.97, 0.97)
    dur = len(x) / SR
    for w, w0, w1 in word_times(x, ln['text'], dur): words.append(dict(w=w, t0=round(t + w0, 3), t1=round(t + w1, 3), line=i, who=ln['who']))
    gap = ln.get('gap', 0.3)
    timing.append(dict(t0=round(t, 3), t1=round(t + dur + gap, 3), text=ln['text'], who=ln['who'], speech_end=round(t + dur, 3)))
    track += [x, np.zeros(int(gap * SR), np.float32)]; t += dur + gap
    print(f'{i:2d} {ln["who"]:6s} {t - dur - gap:6.2f}-{t - gap:6.2f}  {ln["text"][:60]}')
tail = story.get('tail', 1.5); track.append(np.zeros(int(tail * SR), np.float32)); timing[-1]['t1'] = round(t + tail, 3)
sf.write(os.path.join(a.out, 'voice.wav'), np.concatenate(track), SR)
json.dump([timing], open(os.path.join(a.out, 'timing.json'), 'w'), indent=1, ensure_ascii=False)
json.dump(words, open(os.path.join(a.out, 'words.json'), 'w'), indent=1, ensure_ascii=False)
print(f'voice.wav {t + tail:.1f}s, {len(words)} words')
