"""Render every character, pose, expression, scene and icon as contact sheets, and benchmark the renderer.

    python3 showcase.py sheets [outdir]     characters.jpg poses.jpg expressions.jpg scenes.jpg icons.jpg overlays.jpg
    python3 showcase.py bench  [outdir]     bench.json: per-set frame cost, encode scaling by process count, extrapolation

Run it on the machine that renders (the Dell). Honours GROWKAZ_JOBS for the sheets; bench sweeps it itself.
"""
import json, os, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'examples'))
_t = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False)
json.dump([[{'t0': 0.0, 't1': 6.0, 'text': 'x'}]], _t); _t.close()
os.environ['TIMING'] = _t.name  # money_explainer reads timing at import; one dummy 6 s sentence is enough
import cairo
from engine import *
from money_explainer import Shot, C, SETS, speech, qlist, flow
from render import contact_sheet, encode

MODE = sys.argv[1] if len(sys.argv) > 1 else 'sheets'
OUT = sys.argv[2] if len(sys.argv) > 2 else '.'
os.makedirs(OUT, exist_ok=True)
T = 3.2  # a moment after overlays have popped in
MOOD_SETS = ('apt', 'office', 'street', 'dinner', 'roof')


def still(shot):
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H); c = cairo.Context(surf); shot.render(c, T); return surf


def shot(bg='apt', chars=(), ov=None, mood='dusk'):
    s = Shot(0, 0, 0, bg, list(chars), ov, bgargs={'mood': mood} if bg in MOOD_SETS else {})
    return s


def labelled(label, **kw):
    def ov(c, lt): tag(c, lt, 0.1, 360, 150, label)
    return shot(ov=ov, **kw)


def sheets():
    times = {}
    def make(name, shots, cols, width=480):
        t0 = time.time(); surfs = [still(s) for s in shots]
        contact_sheet(surfs, os.path.join(OUT, name), cols=cols, width=width); times[name] = round(time.time() - t0, 2)
        print(f'{name}: {len(shots)} stills in {times[name]}s')
    make('characters.jpg', [labelled(n, chars=[C(n, 960, 1.25, expr='happy')]) for n in CAST], cols=5)
    make('poses.jpg', [labelled(p, chars=[C('you', 960, 1.25, pose=p)]) for p in POSES], cols=4)
    make('expressions.jpg', [labelled(e, chars=[C('you', 960, 1.5, expr=e)]) for e in EXPR], cols=4)
    scenes = []
    for name in SETS:
        for mood in (MOODS if name in MOOD_SETS else ('dusk',)):
            scenes.append(labelled(f'{name} / {mood}', bg=name, mood=mood))
    make('scenes.jpg', scenes, cols=4)
    kinds = ['money', 'bag', 'house', 'heart', 'shield', 'clock', 'trophy', 'scale', 'question', 'bill', 'warning', 'phone',
             'briefcase', 'gear', 'book', 'lock', 'handshake']
    def icons_ov(c, lt):
        for i, k in enumerate(kinds):
            icon(c, lt, 0.1, 260 + (i % 6) * 280, 260 + (i // 6) * 280, k, 0.9)
            text_c(c, k, 260 + (i % 6) * 280, 380 + (i // 6) * 280, 26)
    make('icons.jpg', [shot('plain', ov=icons_ov)], cols=1, width=960)
    you, fr = C('you', 560, 1.25, talk=[(0.1, 3)], expr='happy'), C('friend1', 1360, 1.2, flip=True, pose='point', expr='worried')
    def ov1(c, lt):
        tag(c, lt, 0.1, 360, 250, 'ANNA', 'the narrator'); stamp(c, lt, 0.4, 1500, 260, 'SAVED')
        speech(c, lt, you, 0.2, 5, 'Overlays pop in.', dy=-150); caption(c, lt, 0.3, 5, 'Captions sit at the top.', y=120)
        icon(c, lt, 0.5, 960, 470, 'heart', 1.2)
    def ov2(c, lt):
        qlist(c, lt, 640, 470, 'CHECKLIST', [(0.1, 'First thing', 'check'), (0.5, 'Second thing', 'q'), (0.9, 'Not this', 'x')], w=760)
        flow(c, lt, 0.2, 1.2, 'Before', 'After'); bigword(c, lt, 0.4, 1300, 900, 'BIG WORD', 80)
    def ov3(c, lt):
        bigword(c, lt, 0.1, 960, 380, 'BIG WORD', 100, (1, 0.86, 0.35)); counter(c, lt, 0.2, 2.5, 960, 640, 0, 1500)
    make('overlays.jpg', [shot(chars=[you, fr], ov=ov1), shot('plain', ov=ov2), shot('plain', ov=ov3, mood='night')], cols=3)
    json.dump(times, open(os.path.join(OUT, 'sheets_timing.json'), 'w'))


def bench():
    res = {'host': os.uname().nodename, 'cpus': os.cpu_count(), 'load_avg_at_start': os.getloadavg(), 'resolution': f'{W}x{H}'}
    per = {}
    for name in SETS:  # single-process cost of a full frame (set + one character + dust + vignette + overlays)
        s = labelled('bench', bg=name, chars=[C('you', 960, 1.25, expr='happy', talk=[(0, 6)])])
        still(s); t0 = time.time(); n = 12
        for i in range(n):
            surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H); s.render(cairo.Context(surf), 0.5 + i * 0.4)
        per[name] = round((time.time() - t0) / n, 3)
    res['seconds_per_frame_single_core'] = per
    res['mean_seconds_per_frame_single_core'] = round(sum(per.values()) / len(per), 3)
    # encode scaling on a busy scene with three characters: 4 s = 120 frames, at several process counts
    chars = [C('you', 960, 1.25, talk=[(0, 6)]), C('mom', 520, 1.15), C('dad', 1400, 1.15, flip=True)]
    s = labelled('scale', bg='street', chars=chars, mood='dusk')
    def frame(t): return still_at(s, t)
    scaling = {}
    for jobs in sorted({1, 2, 4, 6, os.cpu_count() or 1}):
        out = os.path.join(OUT, f'bench_{jobs}.mp4'); t0 = time.time()
        encode(frame, 4.0, out, jobs=jobs); wall = time.time() - t0
        scaling[str(jobs)] = {'wall_s': round(wall, 1), 'fps': round(120 / wall, 2), 'render_s_per_video_s': round(wall / 4, 2)}
        os.remove(out); print(f'jobs={jobs}: {wall:.1f}s ({120 / wall:.1f} fps)')
    res['encode_4s_three_characters'] = scaling
    res['load_avg_at_end'] = os.getloadavg()
    json.dump(res, open(os.path.join(OUT, 'bench.json'), 'w'), indent=2); print(json.dumps(res, indent=2))


def still_at(s, t):
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H); s.render(cairo.Context(surf), t); return surf


{'sheets': sheets, 'bench': bench}[MODE]()
