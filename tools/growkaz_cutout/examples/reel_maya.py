"""30 s vertical (1080x1920) suspense reel, "The Vault": four original characters, five scenes, four voices.

    TIMING=timing.json WORDS=words.json python3 reel_maya.py qc|full      (made by scripts/voice_cast.py)
The engine draws a 1920x1080 world; each shot looks through a moving 9:16 window (607x1080 world units) scaled
1.78x, so everything stays vector-sharp. Captions are word-synced (current word lit in the speaker's colour) and sit
at the top, below the Shorts UI. Overlay names are module globals so scripts/sfx.py can place sound effects.
"""
import json, os, sys, cairo
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts')); sys.path.insert(0, HERE)
from engine import *
from money_explainer import Shot, C, SETS, TIM, draw_char
import render as R

WORDS = json.load(open(os.environ.get('WORDS', 'words.json')))
LINES = TIM[0]
VW, VH = 1080, 1920
K = VH / H                       # world units -> pixels
WIN = VW / K                     # visible world width, 607.5
COL = {'N': (1, 1, 1), 'MAYA': (1, .85, .29), 'CRANE': (1, .36, .3), 'LEO': (1, .62, .24)}


def build_chunks():
    chunks, cur = [], []
    for i, w in enumerate(WORDS):
        cur.append(w); nxt = WORDS[i + 1] if i + 1 < len(WORDS) else None
        end = w['w'][-1] in '.?!'; soft = w['w'][-1] in ',:;'
        if nxt is None or nxt['line'] != w['line'] or end or len(cur) >= 3 or (soft and len(cur) >= 2) or sum(len(x['w']) for x in cur) > 20:
            chunks.append(cur); cur = []
    out = []
    for i, ch in enumerate(chunks):
        nxt = chunks[i + 1] if i + 1 < len(chunks) else None
        t1 = nxt[0]['t0'] if nxt and nxt[0]['line'] == ch[0]['line'] else ch[-1]['t1'] + 0.25
        out.append(dict(words=ch, t0=ch[0]['t0'] - 0.04, t1=t1))
    return out


CHUNKS = build_chunks()


def draw_caps(c, t, cx, y=150):
    """Word-synced captions: the spoken word lights up in the speaker's colour and pops."""
    ch = next((k for k in CHUNKS if k['t0'] <= t < k['t1']), None)
    if ch is None: return
    fade = ease((t - ch['t0']) / 0.08)
    font(c, 46, True); words = [w['w'].upper() for w in ch['words']]
    space = te(c, 'M').x_advance * 0.55
    ww = [te(c, w).x_advance for w in words]; widths = [x + space for x in ww]
    lines, cur, cw = [], [], 0
    for i, wd in enumerate(widths):
        if cur and cw + wd > WIN - 50: lines.append(cur); cur, cw = [], 0
        cur.append(i); cw += wd
    lines.append(cur)
    who = ch['words'][0]['who']
    for li, idxs in enumerate(lines):
        total = sum(widths[i] for i in idxs) - space; x = cx - total / 2
        for i in idxs:
            w = ch['words'][i]; on = w['t0'] - 0.02 <= t < max(w['t1'], w['t0'] + 0.1)
            k = 1 + (0.07 * back_out((t - w['t0']) / 0.12) if on else 0)
            c.save(); c.translate(x + ww[i] / 2, y + li * 58); c.scale(k, k); c.move_to(-ww[i] / 2, 0); c.text_path(words[i])
            c.set_line_join(cairo.LINE_JOIN_ROUND); c.set_source_rgba(0.08, 0.05, 0.1, fade); c.set_line_width(10); c.stroke_preserve()
            col = COL[who] if on else (1, 1, 1); c.set_source_rgba(*col, fade); c.fill(); c.restore()
            x += widths[i]


def dark(a, tint=(0.02, 0.0, 0.06)):
    def f(c, t): c.set_source_rgba(*tint, a); c.paint()
    return f


def silhouette(c, ch, t, lt):
    c.push_group(); draw_char(c, ch, t, lt, 3); g = c.pop_group()
    c.set_source_rgba(0.03, 0.02, 0.05, 1); c.mask(g)


def door(holder):
    """Rooftop stairwell door at the right: light spills out, then a silhouette steps into it."""
    def f(c, t):
        lt = t - holder[0].t0; k = ease((lt - 0.5) / 1.2)
        dark(0.38)(c, t)
        if k <= 0: return
        g = cairo.LinearGradient(1330, 0, 880, 0); g.add_color_stop_rgba(0, 1, 0.8, 0.45, 0.55 * k); g.add_color_stop_rgba(1, 1, 0.8, 0.45, 0)
        c.move_to(1290, 600); c.line_to(1290, 1040); c.line_to(1090, 1040); c.line_to(920, 1000); c.close_path(); c.set_source(g); c.fill()
        rrect(c, 1250, 560, 150, 480, 4); c.set_source_rgb(0.1, 0.06, 0.08); c.fill()
        c.save(); c.translate(1300 - 52 * k, 0); rrect(c, 0, 575, 100 * k, 465, 3); c.set_source_rgb(1, 0.86, 0.55); c.fill(); c.restore()
        if lt > 1.4:
            e = ease((lt - 1.4) / 1.4); ch = C('boss', 1480 - 150 * e, 1.05, pose='idle', expr='neutral', flip=True)
            silhouette(c, ch, t, lt)
    return f


def say(i, pad=0.05):
    """Talking window for line i, relative to that line's shot start."""
    return [(pad, LINES[i]['speech_end'] - LINES[i]['t0'])]


def shot(sent, bg, chars, ov, cx=960, mood='dusk', zoom=(1.0, 1.14), fg=None, cx2=None, **kw):
    s = Shot(0, sent[0], sent[1], bg, chars, ov, fg=fg, zoom=zoom, focus=(cx, H*0.55), bgargs=dict(mood=mood, **kw))
    s.cx, s.cx2 = cx, cx if cx2 is None else cx2
    return s


def part1():
    maya = lambda x, **k: C('friend2', x, 1.05, **k)
    S = []
    L, R_ = 825, 1095           # two-character stage inside the 607-wide window centred on x=960
    d = lambda i: LINES[i]['speech_end'] - LINES[i]['t0']
    # 0  street, dusk: the goal
    m, kid = maya(R_, pose='hold', expr='happy'), C('kid', L, 1.05, expr='happy')
    def o(c, lt):
        bigword(c, lt, 0.3, 960, 360, "$1,000", 100, (1, 0.86, 0.35)); icon(c, lt, 0.9, 960, 470, 'money', 0.8)
        tag(c, lt, 1.6, R_, 430, "MAYA", "night-shift hero")
    S.append(shot((0, 0), 'street', [kid, m], o, mood='dusk', zoom=(1.0, 1.1)))
    # 1  office: summoned
    m, boss = maya(L, pose='idle', expr='worried', flip=True), C('boss', R_, 1.05, pose='hips', expr='sly', flip=True)
    def o(c, lt): tag(c, lt, 0.3, R_, 430, "CRANE", "the boss")
    S.append(shot((1, 1), 'office', [m, boss], o, mood='day', zoom=(1.0, 1.1)))
    # 2  accusation (Crane speaks)
    m = maya(L, pose='sad', expr='shock', e=[(d(2) * 0.55, 'sad')], flip=True)
    boss = C('boss', R_, 1.05, pose='point', expr='angry', talk=say(2), flip=True)
    def o(c, lt): stamp(c, lt, d(2) * 0.55, 960, 800, "ACCUSED", rot=-0.08, size=44)
    S.append(shot((2, 2), 'office', [m, boss], o, mood='day', zoom=(1.0, 1.18)))
    # 3  night street: resolve
    m = maya(960, pose='think', expr='angry')
    def o(c, lt): icon(c, lt, 0.4, 960, 400, 'question', 1.1)
    S.append(shot((3, 3), 'street', [m], o, mood='night', zoom=(1.0, 1.15)))
    # 4  roof: the thief
    leo, m = C('friend1', R_, 1.05, pose='hold', expr='sly', flip=True), maya(L, pose='cross', expr='shock')
    def o(c, lt):
        tag(c, lt, 0.3, R_, 430, "LEO", "best friend"); icon(c, lt, 0.8, 960, 700, 'bag', 0.7)
        stamp(c, lt, d(4) * 0.6, 960, 820, "THE THIEF", rot=0.07, size=40)
    S.append(shot((4, 4), 'roof', [m, leo], o, mood='night', zoom=(1.0, 1.1)))
    # 5  confession (Leo)
    leo = C('friend1', R_, 1.05, pose='sad', expr='sad', talk=say(5), flip=True); m = maya(L, pose='idle', expr='worried')
    S.append(shot((5, 5), 'roof', [m, leo], None, mood='night', zoom=(1.0, 1.2)))
    # 6  Maya turns the tables
    m = maya(L, pose='point', expr='angry', talk=say(6)); leo = C('friend1', R_, 1.05, pose='sad', expr='shock', flip=True)
    def o(c, lt): icon(c, lt, 0.5, R_, 430, 'warning', 0.9)
    S.append(shot((6, 6), 'roof', [m, leo], o, mood='night', zoom=(1.05, 1.25), fg=dark(0.18)))
    # 7  Leo whispers (darker, closer)
    leo = C('friend1', R_, 1.05, pose='sad', expr='worried', talk=say(7), flip=True); m = maya(L, pose='cross', expr='shock')
    S.append(shot((7, 7), 'roof', [m, leo], None, mood='night', zoom=(1.12, 1.32), fg=dark(0.3)))
    # 8  the door
    m = maya(900, pose='idle', expr='worried'); leo = C('friend1', 1055, 1.05, pose='idle', expr='shock')
    holder = []
    s8 = shot((8, 8), 'roof', [m, leo], None, mood='night', cx=1120, zoom=(1.05, 1.2), fg=door(holder)); holder.append(s8); S.append(s8)
    # 9  the reveal
    boss = C('boss', 960, 1.5, pose='hips', expr='sly', talk=say(9), flip=False)
    def o(c, lt): stamp(c, lt, 1.5, 960, 860, "TO BE CONTINUED", rot=-0.05, size=38)
    S.append(shot((9, 9), 'roof', [boss], o, mood='night', zoom=(1.15, 1.4), fg=dark(0.42, (0.12, 0.0, 0.02))))
    return S


def frame_fn(shots, dur):
    def frame(t):
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, VW, VH); c = cairo.Context(surf)
        sh = next((s for s in shots if s.t0 <= t < s.t1), shots[-1])
        k = ease((t - sh.t0) / max(0.1, sh.t1 - sh.t0)); cx = sh.cx + (sh.cx2 - sh.cx) * k
        c.save(); c.scale(K, K); c.translate(-(cx - WIN/2), 0)
        sh.render(c, t); draw_caps(c, t, cx)
        c.restore()
        f = 0
        if sh is not shots[0]: f = max(f, 1 - ease((t - sh.t0)/0.2))
        if sh is not shots[-1]: f = max(f, ease((t - (sh.t1 - 0.15))/0.15))
        f = max(f, 1 - ease(t/0.4), ease((t - (dur - 0.7))/0.7))
        if f > 0: c.set_source_rgba(0, 0, 0, f); c.paint()
        return surf
    return frame


if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'qc'
    shots = part1(); dur = TIM[0][-1]['t1']; frame = frame_fn(shots, dur)
    if mode == 'qc':
        ts = [s.t0 + (s.t1 - s.t0) * 0.8 for s in shots]
        print(R.contact_sheet([frame(t) for t in ts], 'reel_qc.jpg', cols=4, width=360))
    else:
        R.encode(frame, dur, 'reel_video.mp4', crf=18)
