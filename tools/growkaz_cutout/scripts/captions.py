"""Word-synced captions shared by every renderer: the spoken word lights up in its speaker's colour and pops.

    chunks = build_chunks(words)                      # words.json: [{w,t0,t1,line,who}]
    draw_caps(c, t, chunks, colors, cx, y, width)     # colors: {who: (r,g,b)}; unknown speakers draw white
"""
import cairo
from engine import font, te, ease, back_out


def build_chunks(words):
    chunks, cur = [], []
    for i, w in enumerate(words):
        cur.append(w); nxt = words[i + 1] if i + 1 < len(words) else None
        end = w['w'][-1] in '.?!'; soft = w['w'][-1] in ',:;'
        if nxt is None or nxt['line'] != w['line'] or end or len(cur) >= 3 or (soft and len(cur) >= 2) or sum(len(x['w']) for x in cur) > 20:
            chunks.append(cur); cur = []
    out = []
    for i, ch in enumerate(chunks):
        nxt = chunks[i + 1] if i + 1 < len(chunks) else None
        t1 = nxt[0]['t0'] if nxt and nxt[0]['line'] == ch[0]['line'] else ch[-1]['t1'] + 0.25
        out.append(dict(words=ch, t0=ch[0]['t0'] - 0.04, t1=t1))
    return out


def draw_caps(c, t, chunks, colors, cx, y, width, size=46, line_h=58):
    ch = next((k for k in chunks if k['t0'] <= t < k['t1']), None)
    if ch is None: return
    fade = ease((t - ch['t0']) / 0.08)
    font(c, size, True); words = [w['w'].upper() for w in ch['words']]
    space = te(c, 'M').x_advance * 0.55
    ww = [te(c, w).x_advance for w in words]; widths = [x + space for x in ww]
    lines, cur, cw = [], [], 0
    for i, wd in enumerate(widths):
        if cur and cw + wd > width: lines.append(cur); cur, cw = [], 0
        cur.append(i); cw += wd
    lines.append(cur)
    who = ch['words'][0].get('who')
    for li, idxs in enumerate(lines):
        total = sum(widths[i] for i in idxs) - space; x = cx - total / 2
        for i in idxs:
            w = ch['words'][i]; on = w['t0'] - 0.02 <= t < max(w['t1'], w['t0'] + 0.1)
            k = 1 + (0.07 * back_out((t - w['t0']) / 0.12) if on else 0)
            c.save(); c.translate(x + ww[i] / 2, y + li * line_h); c.scale(k, k); c.move_to(-ww[i] / 2, 0); c.text_path(words[i])
            c.set_line_join(cairo.LINE_JOIN_ROUND); c.set_source_rgba(0.08, 0.05, 0.1, fade); c.set_line_width(size * 0.22); c.stroke_preserve()
            col = colors.get(who, (1, 1, 1)) if on else (1, 1, 1); c.set_source_rgba(*col, fade); c.fill(); c.restore()
            x += widths[i]
