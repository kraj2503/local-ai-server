"""Everything a story author (or an AI writing the story) may use, in one place, so the UI prompt builder never drifts from the pipeline."""
from __future__ import annotations

from typing import Any

from app.cutout_tales import script_parser as sp
from app.cutout_tales import spec_builder as sb

WORDS_PER_SECOND = 2.6   # measured Kokoro speech rate incl. short pauses
GAP_SECONDS = 0.35

VOICE_NOTES = {
    "bm_george": "warm British male storyteller (the default narrator)",
    "af_heart": "warm, expressive female", "af_bella": "bright, youthful female", "af_nicole": "calm, soft female", "bf_emma": "British female",
    "am_onyx": "deep, serious male", "am_adam": "young, earnest male", "am_michael": "neutral, friendly male", "bm_lewis": "British male",
}
SCENES = {
    "apt": "apartment or living room", "night": "bedroom or room at night", "office": "office", "street": "city street",
    "roof": "rooftop with a big sun or moon", "dinner": "dining room", "stage": "theatre stage with curtains", "plain": "abstract dark backdrop",
}
MOODS = {"dusk": "sunset, sad or reflective", "night": "night, tense or scary", "day": "daylight, neutral or cheerful", "gold": "golden hour, warm or hopeful"}


def estimate_seconds(lines: list[dict[str, str]]) -> float:
    words = sum(len(l["text"].split()) for l in lines)
    return round(0.5 + words / WORDS_PER_SECOND + GAP_SECONDS * len(lines) + 1.2, 1)


def story_options(max_chars: int) -> dict[str, Any]:
    female = [{"id": v, "note": VOICE_NOTES.get(v, "")} for v in sp.FEMALE_VOICES]
    male = [{"id": v, "note": VOICE_NOTES.get(v, "")} for v in sp.MALE_VOICES]
    return {
        "formats": [{"id": "vertical", "label": "Vertical reel 9:16 (up to 2 characters on screen)"}, {"id": "landscape", "label": "Landscape video 16:9 (up to 3 characters on screen)"}],
        "music": [{"id": "calm", "label": "Calm"}, {"id": "suspense", "label": "Suspense (heartbeat, riser, sudden drop before the last line)"}, {"id": "none", "label": "None"}],
        "endings": [{"id": "none", "label": "None"}, {"id": "continued", "label": "TO BE CONTINUED card"}, {"id": "end", "label": "THE END card"}],
        "narrator": {"id": sp.NARRATOR_VOICE, "note": VOICE_NOTES[sp.NARRATOR_VOICE]},
        "voices": {"female": female, "male": male},
        "scenes": [{"id": k, "label": v} for k, v in SCENES.items()],
        "moods": [{"id": k, "label": v} for k, v in MOODS.items()],
        "icons": list(sb.ICONS), "poses": list(sb.POSES), "expressions": list(sb.EXPRS),
        "stamps": [label for _, label in sb._STAMPS],
        "limits": {"max_script_chars": max_chars, "max_lines": sp.MAX_LINES, "max_speakers": sp.MAX_SPEAKERS, "words_per_second": WORDS_PER_SECOND},
    }


def check_script(script: str, max_chars: int) -> dict[str, Any]:
    """Validate a pasted script exactly as the pipeline will read it, and say what it will become."""
    if len(script) > max_chars:
        return {"ok": False, "error": f"The script is {len(script)} characters; the limit is {max_chars}."}
    try:
        lines, cast = sp.parse_script(script)
    except sp.ScriptError as exc:
        return {"ok": False, "error": str(exc)}
    counts = {w: sum(1 for l in lines if l["who"] == w) for w in cast}
    seconds = estimate_seconds(lines)
    warnings: list[str] = []
    if seconds > 75:
        warnings.append(f"About {seconds:.0f} s of speech; reels work best under 60 s.")
    if not any(not c["narrator"] for c in cast.values()):
        warnings.append("No `Name: line` dialogue: the whole story is told by the narrator with a single host character.")
    long_lines = [l for l in lines if len(l["text"].split()) > 28]
    if long_lines:
        warnings.append(f"{len(long_lines)} line(s) over 28 words; short lines cut better into shots.")
    if len(lines) < 4:
        warnings.append("Fewer than 4 lines gives very few shots.")
    return {
        "ok": True, "lines": len(lines), "estimated_seconds": seconds, "warnings": warnings,
        "speakers": [{"name": c["name"], "voice": c["voice"], "character": c["char"], "lines": counts[w], "narrator": c["narrator"]} for w, c in cast.items()],
    }
