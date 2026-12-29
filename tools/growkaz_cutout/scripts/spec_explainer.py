"""Render a narrated cutout explainer from a JSON shot spec (no hand-written Python per video).

    SPEC=spec.json TIMING=timing.json python3 spec_explainer.py PART [qc|full]

spec.json (made by the Home AI planner, or by hand):
  {"parts": [ {"shots": [ {"s": [i0, i1],            # sentence index range inside this part (timing.json)
                           "set": "apt|night|office|street|stage|dinner|plain|roof",
                           "mood": "dusk|night|day|gold",
                           "chars": [ {"n": "you", "x": 960, "s": 1.3, "pose": "idle", "expr": "happy", "flip": false,
                                       "talk": [[0.2, 2.0]], "g": [[2.0, "point"]], "e": [[1.0, "worried"]]} ],
                           "dark": 0.3, "reveal": {"n": "boss", "x": 1250, "s": 1.05},   # tension; door + silhouette entrance
                           "overlays": [ {"k": "tag", "t": 0.4, "x": 400, "y": 300, "title": "X", "sub": "y"},
                                         {"k": "stamp", "t": 1, "x": 1400, "y": 300, "text": "SAVED"},
                                         {"k": "bigword", "t": 1, "x": 960, "y": 300, "text": "FAIRNESS", "size": 90},
                                         {"k": "caption", "t": 0.4, "t1": 3, "text": "...", "y": 150},
                                         {"k": "icon", "t": 1, "x": 400, "y": 500, "kind": "money", "s": 1.0},
                                         {"k": "speech", "c": 0, "t": 0.2, "t1": 2.5, "text": "...", "think": false},
                                         {"k": "qlist", "t": 0.2, "x": 650, "y": 470, "title": "T",
                                          "items": [[0.3, "item", "check|q|x|null"]]},
                                         {"k": "flow", "t": 0.3, "t1": 2.0, "a": "from", "b": "to"} ] } ] } ]}

Overlay names are module globals on purpose: scripts/sfx.py patches them to place sound effects from this module.
Unknown values fall back to safe defaults rather than crashing the render.
"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'examples'))
from engine import *
from money_explainer import Shot, C, speech, qlist, flow, SETS, draw_char
import captions as CAP

TIM = json.load(open(os.environ.get('TIMING', 'timing.json')))
SPEC = json.load(open(os.environ.get('SPEC', 'spec.json')))
_WP = os.environ.get('WORDS', 'words.json')
CHUNKS = CAP.build_chunks(json.load(open(_WP))) if os.path.exists(_WP) else []
COLORS = {k: tuple(v) for k, v in SPEC.get('colors', {}).items()}
VERT = SPEC.get('orientation') == 'vertical'
VW, VH = (1080, 1920) if VERT else (W, H)
K = VH / H                      # vertical: world units -> pixels; the camera looks through a 9:16 window
WIN = VW / K
ICONS = {'money', 'bag', 'house', 'heart', 'shield', 'clock', 'trophy', 'scale', 'question', 'bill', 'warning', 'phone', 'briefcase', 'gear', 'book', 'lock', 'handshake'}


def _num(v, d, lo=None, hi=None):
    try: v = float(v)
    except (TypeError, ValueError): v = d
    if lo is not None: v = max(lo, v)
    if hi is not None: v = min(hi, v)
    return v


def _char(d):
    n = d.get('n') if d.get('n') in CAST else 'you'
    pose = d.get('pose') if d.get('pose') in POSES else 'idle'
    expr = d.get('expr') if d.get('expr') in EXPR else 'neutral'
    g = [(_num(t, 0), p) for t, p in d.get('g', []) if p in POSES]
    e = [(_num(t, 0), x) for t, x in d.get('e', []) if x in EXPR]
    talk = [(_num(a, 0), _num(b, 0)) for a, b in d.get('talk', [])]
    return C(n, _num(d.get('x'), 960, 160, W - 160), _num(d.get('s'), 1.25, 0.8, 1.6), pose, expr, bool(d.get('flip')), g, e, talk)


def _overlay(o, chars):
    """Return a function (c, lt) drawing one overlay, or None if the item is unusable."""
    k = o.get('k'); t = _num(o.get('t'), 0, 0)
    x, y = _num(o.get('x'), 960, 120, W - 120), _num(o.get('y'), 300, 100, H - 100)
    txt = str(o.get('text') or o.get('title') or '')[:90]
    if k == 'tag' and txt:
        sub = str(o.get('sub') or '')[:40] or None
        return lambda c, lt: tag(c, lt, t, x, y, txt, sub)
    if k == 'stamp' and txt:
        return lambda c, lt: stamp(c, lt, t, x, y, txt, size=_num(o.get('size'), 34, 22, 44))
    if k == 'bigword' and txt:
        return lambda c, lt: bigword(c, lt, t, x, y, txt, _num(o.get('size'), 84, 40, 110))
    if k == 'caption' and txt:
        t1 = _num(o.get('t1'), t + 3, t + 0.5)
        return lambda c, lt: caption(c, lt, t, t1, txt, y=_num(o.get('y'), 150, 100, H - 100))
    if k == 'icon' and o.get('kind') in ICONS:
        kind, sc = o['kind'], _num(o.get('s'), 1.0, 0.5, 2.2)
        return lambda c, lt: icon(c, lt, t, x, y, kind, sc)
    if k == 'speech' and txt and chars:
        ch = chars[min(int(_num(o.get('c'), 0, 0)), len(chars) - 1)]
        t1 = _num(o.get('t1'), t + 3, t + 0.8); think = bool(o.get('think'))
        return lambda c, lt: speech(c, lt, ch, t, t1, txt, think=think)
    if k == 'qlist' and o.get('items'):
        items = [(_num(i[0], 0), str(i[1])[:60], i[2] if len(i) > 2 and i[2] in ('check', 'q', 'x') else None) for i in o['items'][:5]]
        title = str(o.get('title') or '')[:40]
        return lambda c, lt: qlist(c, lt, x, y, title, items, w=_num(o.get('w'), 760, 500, 1000), t0=t)
    if k == 'flow' and o.get('a') and o.get('b'):
        t1 = _num(o.get('t1'), t + 1.7, t + 0.5); a, b = str(o['a'])[:70], str(o['b'])[:70]
        return lambda c, lt: flow(c, lt, t, t1, a, b)
    return None


def _dark(a, tint=(0.02, 0.0, 0.06)):
    """Tension: darken the whole shot (drawn over the cast)."""
    def f(c, t): c.set_source_rgba(*tint, a); c.paint()
    return f


def _door(holder, who, door_x, scale):
    """A door at door_x opens with light spilling out, then the silhouette of character `who` steps into it."""
    def f(c, t):
        lt = t - holder[0].t0; k = ease((lt - 0.5) / 1.2)
        if k <= 0: return
        g = cairo.LinearGradient(door_x + 80, 0, door_x - 370, 0); g.add_color_stop_rgba(0, 1, 0.8, 0.45, 0.55 * k); g.add_color_stop_rgba(1, 1, 0.8, 0.45, 0)
        c.move_to(door_x + 40, 600); c.line_to(door_x + 40, 1040); c.line_to(door_x - 160, 1040); c.line_to(door_x - 330, 1000); c.close_path(); c.set_source(g); c.fill()
        rrect(c, door_x, 560, 150, 480, 4); c.set_source_rgb(0.1, 0.06, 0.08); c.fill()
        c.save(); c.translate(door_x + 50 - 52 * k, 0); rrect(c, 0, 575, 100 * k, 465, 3); c.set_source_rgb(1, 0.86, 0.55); c.fill(); c.restore()
        if lt > 1.4:
            e = ease((lt - 1.4) / 1.4); ch = C(who, door_x + 230 - 150 * e, scale, pose='idle', expr='neutral', flip=True)
            c.push_group(); draw_char(c, ch, t, lt, 3); grp = c.pop_group(); c.set_source_rgba(0.03, 0.02, 0.05, 1); c.mask(grp)
    return f


def build_part(pi):
    shots = []
    for sd in SPEC['parts'][pi]['shots']:
        i0, i1 = (int(v) for v in sd['s']); n = len(TIM[pi])
        i0 = min(max(i0, 0), n - 1); i1 = min(max(i1, i0), n - 1)
        chars = [_char(d) for d in sd.get('chars', [])[:4]]
        fns = [f for f in (_overlay(o, chars) for o in sd.get('overlays', [])[:6]) if f]
        def ov(c, lt, fns=fns):
            for f in fns: f(c, lt)
        bg = sd.get('set') if sd.get('set') in SETS else 'plain'
        mood = sd.get('mood') if sd.get('mood') in MOODS else 'dusk'
        args = {'mood': mood} if bg in ('apt', 'office', 'street', 'dinner', 'roof') else {}
        cx = _num(sd.get('cx'), 960, WIN / 2, W - WIN / 2) if VERT else 960
        zoom = (1.0, 1.08) if VERT else (1.0, 1.1)   # gentle push-in; never enough to crop the cast out
        holder = []
        dark = _num(sd.get('dark'), 0, 0, 0.5); rv = sd.get('reveal') if isinstance(sd.get('reveal'), dict) else None
        parts = ([_dark(dark)] if dark else []) + ([_door(holder, rv.get('n') if rv.get('n') in CAST else 'boss', _num(rv.get('x'), 1250, 900, 1700), _num(rv.get('s'), 1.05, 0.9, 1.4))] if rv else [])
        fg = (lambda c, t, parts=parts: [f(c, t) for f in parts]) if parts else None
        sh = Shot(pi, i0, i1, bg, chars, ov, fg=fg, zoom=zoom, focus=(cx, H * 0.55), bgargs=args); sh.cx = cx
        holder.append(sh); shots.append(sh)
    return shots


for _n in range(1, len(TIM) + 1):  # part1(), part2(), ... as sfx.py expects
    globals()[f'part{_n}'] = (lambda pi=_n - 1: build_part(pi))

def frame_fn(shots, dur):
    def frame(t):
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, VW, VH); c = cairo.Context(surf)
        sh = next((x for x in shots if x.t0 <= t < x.t1), shots[-1]); cx = getattr(sh, 'cx', W / 2)
        c.save()
        if VERT: c.scale(K, K); c.translate(-(cx - WIN / 2), 0)
        sh.render(c, t)
        CAP.draw_caps(c, t, CHUNKS, COLORS, cx if VERT else W / 2, 150 if VERT else H - 80, (WIN - 50) if VERT else W - 400, size=46 if VERT else 52)
        c.restore()
        f = 0
        if sh is not shots[0]: f = max(f, 1 - ease((t - sh.t0) / 0.2))
        if sh is not shots[-1]: f = max(f, ease((t - (sh.t1 - 0.15)) / 0.15))
        f = max(f, 1 - ease(t / 0.4), ease((t - (dur - 0.7)) / 0.7))
        if f > 0: c.set_source_rgba(0, 0, 0, f); c.paint()
        return surf
    return frame


if __name__ == '__main__':
    from render import encode, contact_sheet
    part = int(sys.argv[1]); mode = sys.argv[2] if len(sys.argv) > 2 else 'full'
    shots = build_part(part - 1); dur = TIM[part - 1][-1]['t1']; frame = frame_fn(shots, dur)
    if mode == 'qc':
        ts = [x.t0 + (x.t1 - x.t0) * 0.7 for x in shots]
        print(contact_sheet([frame(t) for t in ts], f'qc{part}.jpg', cols=6 if VERT else 4, width=300 if VERT else 480))
    else:
        encode(frame, dur, f'part{part}_video.mp4', crf=18)
