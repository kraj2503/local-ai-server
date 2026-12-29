"""Parse a Cutout Tales script into spoken lines with speakers, and assign each speaker a voice, colour and character.

Script format (all optional): `Name: what they say` makes Name a character with their own voice; `Name [voice]: text`
picks a specific Kokoro voice. Every other line is the narrator. Narration is cut into sentences (one beat each);
a character's line stays whole.
"""
from __future__ import annotations

import re
from typing import Any

NARRATOR = "NARRATOR"
NARRATOR_VOICE = "bm_george"
FEMALE_VOICES = ("af_heart", "af_bella", "af_nicole", "bf_emma")
MALE_VOICES = ("am_onyx", "am_adam", "am_michael", "bm_lewis")
FEMALE_NAMES = frozenset("""maya anna mia sara sarah emma lily lucy nora zoe ella eva amy kate katie jane julia laura lisa mom mother mum
    grandma queen princess sister aunt ruth alice grace hannah olivia sophia priya riya anika meera maria rosa ivy""".split())
MALE_NAMES = frozenset("""leo crane tom jack sam max ben dan david john james peter paul mark luke adam alex noah liam oscar henry
    dad father king prince brother uncle boss sheriff grandpa raj arjun ravi rohan kabir amir carlos pip boone""".split())
FEMALE_CHARS = ("friend2", "mom")
MALE_CHARS = ("boss", "friend1", "dad", "hero", "worker", "rich", "you")
HOST_CHAR = "you"
COLORS = ((1.0, 0.85, 0.29), (1.0, 0.36, 0.3), (1.0, 0.62, 0.24), (0.45, 0.85, 1.0), (0.7, 1.0, 0.5), (0.9, 0.6, 1.0))
MAX_LINES = 60
MAX_SPEAKERS = 5

_SPEAKER_RE = re.compile(r"^([A-Z][\w.'-]*(?: [\w.'-]+){0,2}?)(?:\s*\[([a-z]{2}_[a-z]+)\])?\s*:\s*(.+)$")
_SENTENCE_RE = re.compile(r"(?<=[.?!”\"])\s+(?=[A-Z“\"'])")


class ScriptError(ValueError):
    pass


def _sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENTENCE_RE.split(" ".join(text.split())) if p.strip()]
    merged: list[str] = []
    for part in parts:  # fold fragments like "Dr." or one-word tails into the previous beat
        if merged and (len(part) < 12 or len(merged[-1]) < 12):
            merged[-1] += " " + part
        else:
            merged.append(part)
    return merged


def parse_script(script: str) -> tuple[list[dict[str, str]], dict[str, dict[str, Any]]]:
    """Return (lines, cast). lines: [{who, text}]; cast: {who: {voice, char, color, name, narrator}}."""
    lines: list[dict[str, str]] = []
    voices: dict[str, str | None] = {}
    names: dict[str, str] = {}
    for raw in script.splitlines():
        raw = raw.strip()
        if not raw:
            continue
        match = _SPEAKER_RE.match(raw)
        if match:
            name, voice, text = match.group(1).strip(), match.group(2), match.group(3).strip()
            who = name.upper()
            if who in {"NARRATOR", "NARRATION", "N", "VOICEOVER"}:
                who, voice = NARRATOR, voice or None
            else:
                names.setdefault(who, name)
            voices.setdefault(who, voice)
            if voice:
                voices[who] = voice
            lines.append({"who": who, "text": text})
        else:
            voices.setdefault(NARRATOR, None)
            for sentence in _sentences(raw):
                lines.append({"who": NARRATOR, "text": sentence})
    if not lines:
        raise ScriptError("The script is empty.")
    if len(lines) > MAX_LINES:
        raise ScriptError(f"The script has {len(lines)} spoken lines; the limit is {MAX_LINES}.")
    speakers = [w for w in dict.fromkeys(l["who"] for l in lines) if w != NARRATOR]
    if len(speakers) > MAX_SPEAKERS:
        raise ScriptError(f"Too many characters ({len(speakers)}); the limit is {MAX_SPEAKERS}.")

    cast: dict[str, dict[str, Any]] = {}
    used_voices = {NARRATOR_VOICE}
    used_chars: set[str] = set()
    if NARRATOR in {l["who"] for l in lines}:
        cast[NARRATOR] = {"voice": voices.get(NARRATOR) or NARRATOR_VOICE, "char": None, "color": (1.0, 1.0, 1.0), "name": "Narrator", "narrator": True}
    last_female: bool | None = None
    for i, who in enumerate(speakers):
        voice = voices.get(who)
        first = who.split()[0].lower()
        if voice:
            female = voice[:2] in ("af", "bf")
        else:
            female = True if first in FEMALE_NAMES else False if first in MALE_NAMES else (not last_female if last_female is not None else False)
            options = FEMALE_VOICES if female else MALE_VOICES
            voice = next((v for v in options if v not in used_voices), options[i % len(options)])
        last_female = female
        used_voices.add(voice)
        candidates = FEMALE_CHARS if female else MALE_CHARS
        char = next((c for c in candidates if c not in used_chars), None) or next((c for c in FEMALE_CHARS + MALE_CHARS if c not in used_chars), HOST_CHAR)
        used_chars.add(char)
        cast[who] = {"voice": voice, "char": char, "color": COLORS[i % len(COLORS)], "name": names.get(who, who.title()), "narrator": False}
    if not speakers:  # pure narration: a host character stands on screen
        cast[NARRATOR]["char"] = HOST_CHAR
    return lines, cast


def story_json(lines: list[dict[str, str]], cast: dict[str, dict[str, Any]], speed: float, lead_in: float = 0.5, tail: float = 1.2) -> dict[str, Any]:
    """Input for tools/growkaz_cutout/scripts/voice_cast.py."""
    out_lines = []
    for i, line in enumerate(lines):
        nxt = lines[i + 1]["who"] if i + 1 < len(lines) else None
        gap = 0.3 + (0.15 if nxt and nxt != line["who"] else 0) + (0.15 if line["text"].rstrip("”\"").endswith("?") else 0)
        out_lines.append({"who": line["who"], "text": line["text"], "gap": round(gap, 2)})
    return {
        "cast": {who: {"voice": c["voice"], "speed": round((0.95 if c["narrator"] else 1.0) * speed, 3)} for who, c in cast.items()},
        "lines": out_lines, "lead_in": lead_in, "tail": tail,
    }
