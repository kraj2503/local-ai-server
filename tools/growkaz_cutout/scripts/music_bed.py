"""Synthesised suspense music bed plus sound cues (no samples, so no licensing). Pure numpy.

    python3 music_bed.py --duration 33 --out bed.wav --cues cues.wav [--heart 21.7] [--creak 27.9] [--riser 30.5 --drop 31.9]
bed.wav : dark detuned drone, sparse minor music-box notes, a heartbeat that quickens from --heart, a riser to --drop
          where the music cuts to a bare drone (the quiet before a reveal).
cues.wav: a door creak at --creak and a low boom at the end (--drop + 0.25), for mixing as sound effects.
"""
import argparse, wave
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument('--duration', type=float, required=True); ap.add_argument('--out', default='bed.wav'); ap.add_argument('--cues', default='cues.wav')
ap.add_argument('--mood', choices=['suspense', 'calm'], default='suspense'); ap.add_argument('--heart', type=float); ap.add_argument('--creak', type=float); ap.add_argument('--riser', type=float); ap.add_argument('--drop', type=float)
a = ap.parse_args()
SR = 44100; N = int((a.duration + 0.5) * SR); t = np.arange(N) / SR
rng = np.random.default_rng(7)


def place(track, snd, at):
    i = int(at * SR)
    if 0 <= i < len(track): track[i:i + len(snd)] += snd[:len(track) - i]


def env(n, atk=0.003, dec=8.0):
    x = np.arange(n) / SR; return np.minimum(1, x / atk) * np.exp(-x * dec)


# --- drone: A1 + a dissonant minor second above, slow swell, rises in level toward the end
ramp = np.interp(t, [0, a.duration * 0.55, a.duration], [0.35, 0.6, 1.0])
if a.mood == 'calm':   # warm A-major pad, flat level, no tension
    drone = sum(w * np.sin(2 * np.pi * f * t + p) for f, w, p in ((110, 1, 0), (138.6, .6, 1), (164.8, .7, 2), (220, .35, 3), (277.2, .15, 4)))
    drone *= (0.85 + 0.15 * np.sin(2 * np.pi * 0.08 * t)) * 0.2
else:
    drone = sum(w * np.sin(2 * np.pi * f * t + p) for f, w, p in ((55, 1, 0), (110, .5, 1), (58.3, .55, 2), (82.4, .35, 3), (164.8, .12, 4)))
    drone *= (0.8 + 0.2 * np.sin(2 * np.pi * 0.11 * t)) * ramp * 0.25
# --- music box: sparse A-minor notes, each a decaying bell
notes = [880.0, 659.3, 698.5, 523.3, 659.3, 440.0, 523.3, 392.0] if a.mood == 'suspense' else [659.3, 554.4, 880.0, 740.0, 659.3, 554.4, 440.0, 554.4]
box = np.zeros(N); at = 1.2; k = 0
while at < (a.drop or a.duration) - 0.5:
    n = int(1.6 * SR); x = np.arange(n) / SR; f = notes[k % len(notes)]
    place(box, 0.09 * (np.sin(2 * np.pi * f * x) + 0.35 * np.sin(2 * np.pi * 2.0 * f * x)) * env(n, 0.002, 2.8), at)
    at += rng.choice([1.6, 2.4, 3.2]) * (0.6 if a.heart and at > a.heart else 1.0); k += 1
# --- heartbeat lub-dub, quickening
beat = np.zeros(N)
if a.heart:
    at, period = a.heart, 1.15
    while at < (a.drop or a.duration):
        for off, g in ((0, 1.0), (0.17, 0.7)):
            n = int(0.28 * SR); x = np.arange(n) / SR; f = 62 * np.exp(-x * 9) + 38
            place(beat, g * 0.7 * np.sin(2 * np.pi * np.cumsum(f) / SR) * env(n, 0.002, 13), at + off)
        at += period; period = max(0.62, period * 0.93)
# --- riser: filtered noise swelling into the drop
riser = np.zeros(N)
if a.riser and a.drop:
    i0, i1 = int(a.riser * SR), int(a.drop * SR); x = rng.standard_normal(i1 - i0); x = x - np.convolve(x, np.ones(40) / 40, 'same')
    g = np.linspace(0, 1, i1 - i0) ** 2.2; riser[i0:i1] = x * g * 0.12 + np.sin(2 * np.pi * np.cumsum(np.linspace(180, 900, i1 - i0)) / SR) * g * 0.05
bed = drone + box + beat + riser
if a.drop:  # the cut: everything but a faint drone falls away at the drop, then slowly returns
    cut = np.interp(t, [a.drop - 0.05, a.drop + 0.02, a.drop + 1.6, a.duration + 0.5], [1, 0.12, 0.25, 0.5]); cut[t < a.drop - 0.05] = 1
    bed = drone * (0.5 + 0.5 * cut) + (box + beat + riser) * cut
bed = bed / max(1e-6, np.abs(bed).max()) * 0.8
# --- cues
cues = np.zeros(N)
if a.creak:
    n = int(1.9 * SR); x = np.arange(n) / SR; nz = rng.standard_normal(n)
    fr = 150 + 120 * np.sin(2 * np.pi * 1.3 * x) + 90 * x; saw = np.sign(np.sin(2 * np.pi * np.cumsum(fr) / SR)) * 0.5 + nz * 0.25
    saw = np.convolve(saw, np.ones(18) / 18, 'same'); gate = (np.sin(2 * np.pi * 7 * x) > -0.35) * np.minimum(1, x / 0.2) * np.exp(-x * 0.9)
    place(cues, 0.32 * saw * gate, a.creak)
if a.drop:
    n = int(2.2 * SR); x = np.arange(n) / SR; f = 70 * np.exp(-x * 2.5) + 32
    place(cues, 0.9 * np.sin(2 * np.pi * np.cumsum(f) / SR) * env(n, 0.004, 1.6) + 0.15 * rng.standard_normal(n) * env(n, 0.001, 18), a.drop + 0.25)
cues = cues / max(1e-6, np.abs(cues).max()) * 0.9 if np.abs(cues).max() > 0 else cues
for name, y in ((a.out, bed), (a.cues, cues)):
    with wave.open(name, 'w') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes())
    print(name)
