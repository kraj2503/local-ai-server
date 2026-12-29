"""30 s vertical (1080x1920) drama reel, "The Vault": four original characters, five scenes.

    SPEC-less: shots are hand-authored below. TIMING=timing.json python3 reel_maya.py qc|full
The engine draws a 1920x1080 world; each shot looks through a moving 9:16 window (607x1080 world units) scaled
1.78x, so everything stays vector-sharp. Captions sit at the top (below the Shorts UI), action in the middle.
Overlay names are module globals so scripts/sfx.py can place sound effects from this module.
"""
import json, os, sys, cairo
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts')); sys.path.insert(0, HERE)
from engine import *
from money_explainer import Shot, C, SETS, TIM
import render as R

VW, VH = 1080, 1920
K = VH / H                       # world units -> pixels
WIN = VW / K                     # visible world width, 607.5


def speech(c, lt, ch, t0, t1, txt, think=False, cx=960, dy=-170, **k):
    """Speech bubble kept inside the 9:16 window, tail aimed at the speaker's head."""
    if c is None: return
    hx, hy = ch['x'], ch['y'] - (560 if CAST[ch['n']].get('chibi') else 470) * ch['s'] * (0.62 if CAST[ch['n']].get('chibi') else 1)
    bx = max(cx - WIN/2 + 190, min(cx + WIN/2 - 190, hx)); by = max(300, hy + dy)
    bubble(c, lt, t0, t1, bx, by, txt, tip=(hx - bx, hy - by - 30), size=32, maxw=360, think=think)


def vcap(c, lt, t0, t1, txt, cx=960, y=150):
    """Two-line subtitle: white text, dark outline, top of the frame."""
    if c is None or lt < t0 or lt > t1: return
    k = ease((lt - t0)/0.2) * (1 - ease((lt - (t1 - 0.2))/0.2))
    font(c, 40, True); lines = wrap(c, txt.upper(), 40, WIN - 70)
    c.save(); c.translate(cx, y)
    for i, ln in enumerate(lines[:3]):
        e = te(c, ln); c.move_to(-e.width/2, i*50); c.text_path(ln)
        c.set_line_join(cairo.LINE_JOIN_ROUND); c.set_source_rgba(0.08, 0.05, 0.1, k); c.set_line_width(9); c.stroke_preserve()
        c.set_source_rgba(1, 1, 1, k); c.fill()
    c.restore()


def shot(sent, bg, chars, ov, cx=960, mood='dusk', zoom=(1.0, 1.14), cx2=None, **kw):
    s = Shot(0, sent[0], sent[1], bg, chars, ov, zoom=zoom, focus=(cx, H*0.55), bgargs=dict(mood=mood, **kw))
    s.cx, s.cx2 = cx, cx if cx2 is None else cx2
    return s


def part1():
    maya = lambda x, **k: C('friend2', x, 1.4, **k)
    S = []
    # 0  street, dusk: the goal
    m, kid = maya(1060, pose='hold', expr='happy'), C('kid', 860, 1.35, expr='happy')
    def o(c, lt):
        bigword(c, lt, 0.3, 960, 330, "$1,000", 100, (1, 0.86, 0.35)); icon(c, lt, 0.9, 960, 500, 'money', 1.0)
        tag(c, lt, 1.6, 960, 740, "MAYA", "night-shift hero"); vcap(c, lt, 0.2, 4.2, "She saved for her brother's surgery")
    S.append(shot((0, 0), 'street', [kid, m], o, mood='dusk'))
    # 1  office: summoned
    m, boss = maya(800, pose='idle', expr='worried', flip=True), C('boss', 1120, 1.4, pose='hips', expr='sly', flip=True)
    def o(c, lt):
        tag(c, lt, 0.3, 960, 330, "CRANE", "the boss"); vcap(c, lt, 0.2, 2.2, "Then the boss called her in")
    S.append(shot((1, 1), 'office', [m, boss], o, mood='day'))
    # 2-3  accusation
    m, boss = maya(800, pose='sad', expr='shock', e=[(3.4, 'sad')], flip=True), C('boss', 1120, 1.4, pose='point', expr='angry', talk=[(0.1, 2.0), (2.2, 4.4)], flip=True)
    def o(c, lt):
        speech(c, lt, boss, 0.2, 2.2, "The vault is empty.", cx=960); speech(c, lt, boss, 2.3, 4.6, "Your name is on the log.", cx=960)
        stamp(c, lt, 3.0, 960, 560, "ACCUSED", rot=-0.08, size=44)
    S.append(shot((2, 3), 'office', [m, boss], o, mood='day', zoom=(1.0, 1.2)))
    # 4  night street: resolve
    m = maya(960, pose='think', expr='angry')
    def o(c, lt):
        icon(c, lt, 0.4, 960, 340, 'question', 1.3); vcap(c, lt, 0.2, 4.0, "Innocent, she hunted the truth")
    S.append(shot((4, 4), 'street', [m], o, mood='night', zoom=(1.0, 1.2)))
    # 5  roof: the thief
    leo, m = C('friend1', 1130, 1.4, pose='hold', expr='sly'), maya(800, pose='cross', expr='shock')
    def o(c, lt):
        tag(c, lt, 0.3, 1130, 330, "LEO", "best friend"); icon(c, lt, 0.8, 1280, 640, 'bag', 0.9)
        stamp(c, lt, 2.2, 800, 520, "THE THIEF", rot=0.07, size=40); vcap(c, lt, 0.2, 5.0, "At midnight she found the thief")
    S.append(shot((5, 5), 'roof', [m, leo], o, mood='night', cx=960, cx2=1020))
    # 6-7  confession
    leo, m = C('friend1', 1130, 1.4, pose='sad', expr='sad', talk=[(0.1, 2.4), (2.6, 4.2)], flip=True), maya(800, pose='idle', expr='worried')
    def o(c, lt):
        speech(c, lt, leo, 0.2, 2.5, "My father owes everyone.", cx=960); speech(c, lt, leo, 2.6, 4.8, "I had no choice.", cx=960)
    S.append(shot((6, 7), 'roof', [m, leo], o, mood='night', zoom=(1.0, 1.22)))
    # 8  the choice
    m, leo = maya(800, pose='think', expr='think'), C('friend1', 1130, 1.4, pose='sad', expr='sad', flip=True)
    def o(c, lt):
        icon(c, lt, 0.4, 960, 360, 'scale', 1.4); vcap(c, lt, 0.2, 3.4, "Ruin him, or forgive him?")
    S.append(shot((8, 8), 'roof', [m, leo], o, mood='night', zoom=(1.0, 1.24)))
    # 9  resolution, warm
    m, leo, kid = maya(960, pose='present', expr='happy'), C('friend1', 1180, 1.35, expr='happy', flip=True), C('kid', 760, 1.3, expr='happy')
    def o(c, lt):
        bigword(c, lt, 0.4, 960, 330, "SECOND", 90, (1, 0.86, 0.35)); bigword(c, lt, 0.8, 960, 440, "CHANCE", 90, (1, 0.86, 0.35))
        icon(c, lt, 1.6, 960, 600, 'heart', 1.1)
    S.append(shot((9, 9), 'apt', [kid, m, leo], o, mood='gold', couch_=False, zoom=(1.0, 1.16)))
    return S


def frame_fn(shots, dur):
    def frame(t):
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, VW, VH); c = cairo.Context(surf)
        sh = next((s for s in shots if s.t0 <= t < s.t1), shots[-1])
        k = ease((t - sh.t0) / max(0.1, sh.t1 - sh.t0)); cx = sh.cx + (sh.cx2 - sh.cx) * k
        c.save(); c.scale(K, K); c.translate(-(cx - WIN/2), 0)
        sh.render(c, t)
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
