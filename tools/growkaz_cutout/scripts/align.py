"""Sentence timings for a narrated video -> timing.json

    python3 align.py script.txt part1.wav [part2.wav ...]   (one script paragraph per audio file)

Output: [[{t0, t1, text}, ...] per part], times in seconds inside that part. Shots index into it (see money_explainer.py).
Method: faster-whisper word timestamps when it is installed (accurate to ~0.1 s), otherwise pause detection with
ffmpeg silencedetect (good when the voiceover has clear pauses between sentences). Force one with --method whisper|pauses.
"""
import json, re, subprocess, sys

args = [x for x in sys.argv[1:] if not x.startswith('--')]
method = next((x.split('=', 1)[1] for x in sys.argv[1:] if x.startswith('--method=')), 'auto')
paras = [p for p in open(args[0]).read().split('\n') if p.strip()]
files = args[1:]
if len(paras) != len(files):
    sys.exit(f'{len(paras)} non-empty script lines/paragraphs but {len(files)} audio files: give one audio file per paragraph')

SPLIT = r'(?<=[.?!”])\s+(?=[A-Z“"])'
def sentences(para): return [s.strip() for s in re.split(SPLIT, para) if s.strip()]
def duration(f): return float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', f]))

model = None
if method in ('auto', 'whisper'):
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel('small.en', device='cpu', compute_type='int8')
    except Exception as e:
        if method == 'whisper': sys.exit(f'faster-whisper unavailable: {e}')

def by_whisper(para, f, dur):
    sents = sentences(para)
    segs, _ = model.transcribe(f, word_timestamps=True, language='en')
    words = [w for s in segs for w in s.words]
    if not words: return None
    # map each script word to a recognised word by relative position (robust to small ASR differences)
    counts = [len(s.split()) for s in sents]; total = sum(counts); n = len(words)
    out, cum = [], 0
    for s, k in zip(sents, counts):
        a = words[min(n - 1, round(cum / total * n))]; cum += k
        b = words[min(n - 1, max(0, round(cum / total * n) - 1))]
        out.append({'t0': round(a.start, 2), 't1': round(b.end, 2), 'text': s})
    out[0]['t0'] = 0.0
    for i in range(len(out) - 1): out[i]['t1'] = out[i + 1]['t0']   # contiguous: each shot lasts until the next sentence
    out[-1]['t1'] = round(dur, 2)
    return out

def by_pauses(para, f, dur):
    log = subprocess.run(['ffmpeg', '-i', f, '-af', 'silencedetect=n=-35dB:d=0.25', '-f', 'null', '-'], capture_output=True, text=True).stderr
    st = [float(x) for x in re.findall(r'silence_start: ([\d.]+)', log)]; en = [float(x) for x in re.findall(r'silence_end: ([\d.]+)', log)]
    gaps = [(a + b) / 2 for a, b in zip(st, en)]
    sents = sentences(para)
    w = [len(s.split()) for s in sents]; tot = sum(w)
    speech_start = en[0] if st and st[0] < 0.05 else 0.0
    speech_end = st[-1] if st and st[-1] > dur - 3 else dur
    span = speech_end - speech_start
    cum = 0; bounds = [speech_start]
    for x in w[:-1]:
        cum += x; est = speech_start + span * cum / tot
        near = min(gaps, key=lambda g: abs(g - est)) if gaps else est
        bounds.append(near if abs(near - est) < 2.0 and near > bounds[-1] + 0.5 else est)
    bounds.append(dur)
    return [{'t0': round(bounds[i], 2), 't1': round(bounds[i + 1], 2), 'text': sents[i]} for i in range(len(sents))]

out = []
for para, f in zip(paras, files):
    dur = duration(f)
    res = by_whisper(para, f, dur) if model else None
    used = 'whisper' if res else 'pauses'
    out.append(res or by_pauses(para, f, dur))
    print(f'{f}: {dur:.1f}s, {len(out[-1])} sentences ({used})')
json.dump(out, open('timing.json', 'w'), indent=1, ensure_ascii=False)
print('timing.json')
