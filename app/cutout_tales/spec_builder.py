"""Turn sentence timings into a shot spec for tools/growkaz_cutout/scripts/spec_explainer.py.

Shot boundaries are always computed here, so the video covers the whole narration. A local LLM (Ollama) only fills in
the visual design of each shot; every shot is sanitised, and any shot the model gets wrong falls back to a
deterministic design. Pure Python: no rendering libraries needed.
"""
from __future__ import annotations

import json
import re
from typing import Any, Awaitable, Callable

SETS = ("apt", "night", "office", "street", "stage", "dinner", "plain", "roof")
MOODS = ("dusk", "night", "day", "gold")
CHARS = ("you", "mom", "dad", "boss", "rich", "hero", "friend1", "friend2", "kid", "worker")
POSES = ("idle", "hips", "cross", "point", "shrug", "think", "wave", "up", "sad", "hold", "present")
EXPRS = ("neutral", "happy", "worried", "angry", "sly", "think", "sad", "shock")
ICONS = ("money", "bag", "house", "heart", "shield", "clock", "trophy", "scale", "question", "bill",
         "warning", "phone", "briefcase", "gear", "book", "lock", "handshake")
OVERLAY_KINDS = ("tag", "stamp", "bigword", "caption", "icon", "speech", "qlist", "flow")

MIN_SHOT_SECONDS = 3.0
MAX_SHOT_SENTENCES = 3
MAX_OVERLAYS = 4

Timing = list[list[dict[str, Any]]]
LLMCall = Callable[[str], Awaitable[str]]

_ICON_WORDS = {
    "money": ("money", "cash", "rich", "wealth", "income", "salary", "pay", "earn", "profit", "price", "cost"),
    "house": ("home", "house", "family", "rent"),
    "heart": ("love", "care", "kind", "friend", "feel", "grateful"),
    "shield": ("safe", "protect", "security", "emergency", "trust"),
    "clock": ("time", "hour", "day", "year", "wait", "deadline"),
    "trophy": ("win", "success", "best", "goal", "achieve"),
    "scale": ("fair", "balance", "choice", "decide", "compare"),
    "question": ("why", "how", "what", "wonder", "ask", "?"),
    "warning": ("danger", "risk", "warn", "problem", "mistake", "fear"),
    "book": ("learn", "story", "read", "school", "history", "know"),
    "briefcase": ("work", "job", "career", "business", "company"),
    "handshake": ("deal", "agree", "together", "partner", "team"),
    "lock": ("secret", "private", "locked", "hidden"),
    "gear": ("system", "process", "build", "machine", "tool"),
    "phone": ("phone", "call", "message", "online", "app"),
}
_SET_CYCLE = ("apt", "street", "office", "night", "plain", "roof", "dinner", "stage")
_MOOD_CYCLE = ("dusk", "day", "gold", "night")
_POSE_CYCLE = ("present", "idle", "hips", "hold", "think", "point")


def group_shots(sentences: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """Group consecutive sentences into shots of at least MIN_SHOT_SECONDS and at most MAX_SHOT_SENTENCES sentences."""
    groups: list[tuple[int, int]] = []
    i = 0
    n = len(sentences)
    while i < n:
        j = i
        while j < n - 1 and (sentences[j]["t1"] - sentences[i]["t0"]) < MIN_SHOT_SECONDS and (j - i + 1) < MAX_SHOT_SENTENCES:
            j += 1
        groups.append((i, j))
        i = j + 1
    if len(groups) > 1 and (sentences[groups[-1][1]]["t1"] - sentences[groups[-1][0]]["t0"]) < 1.5:
        a, _ = groups[-2]
        groups[-2:] = [(a, groups[-1][1])]
    return groups


def _shorten(text: str, limit: int = 64) -> str:
    text = " ".join(text.split()).strip("“”\"' ")
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"


def _icon_for(text: str) -> str | None:
    lowered = text.lower()
    for kind, words in _ICON_WORDS.items():
        if any(re.search(rf"\b{re.escape(w)}", lowered) if w != "?" else "?" in lowered for w in words):
            return kind
    return None


def heuristic_shot(index: int, text: str, duration: float) -> dict[str, Any]:
    expr = "think" if "?" in text else "happy" if "!" in text else "neutral"
    side = 420 if index % 2 == 0 else 1500
    overlays: list[dict[str, Any]] = [
        {"k": "caption", "t": 0.4, "t1": max(1.0, duration - 0.3), "text": _shorten(text), "y": 150}
    ]
    icon = _icon_for(text)
    if icon:
        overlays.append({"k": "icon", "t": 0.9, "x": side, "y": 480, "kind": icon, "s": 1.1})
    return {
        "set": _SET_CYCLE[index % len(_SET_CYCLE)],
        "mood": _MOOD_CYCLE[index % len(_MOOD_CYCLE)],
        "chars": [{"n": "you", "x": 960, "s": 1.3, "pose": _POSE_CYCLE[index % len(_POSE_CYCLE)], "expr": expr,
                   "talk": [[0.2, round(max(0.5, duration - 0.3), 2)]]}],
        "overlays": overlays,
    }


def _num(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        return max(lo, min(hi, float(value)))
    except (TypeError, ValueError):
        return default


def _sanitize_char(raw: Any, duration: float) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    char: dict[str, Any] = {
        "n": raw.get("n") if raw.get("n") in CHARS else "you",
        "x": _num(raw.get("x"), 960, 200, 1720),
        "s": _num(raw.get("s"), 1.25, 0.9, 1.4),
        "pose": raw.get("pose") if raw.get("pose") in POSES else "idle",
        "expr": raw.get("expr") if raw.get("expr") in EXPRS else "neutral",
        "flip": bool(raw.get("flip")),
    }
    talk = []
    for pair in (raw.get("talk") or [])[:3]:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            a, b = _num(pair[0], 0, 0, duration), _num(pair[1], 0, 0, duration)
            if b > a:
                talk.append([a, b])
    char["talk"] = talk
    for key, allowed in (("g", POSES), ("e", EXPRS)):
        items = []
        for pair in (raw.get(key) or [])[:3]:
            if isinstance(pair, (list, tuple)) and len(pair) == 2 and pair[1] in allowed:
                items.append([_num(pair[0], 0, 0, duration), pair[1]])
        char[key] = items
    return char


def _sanitize_overlay(raw: Any, duration: float, n_chars: int) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("k") not in OVERLAY_KINDS:
        return None
    kind = raw["k"]
    out: dict[str, Any] = {"k": kind, "t": _num(raw.get("t"), 0.4, 0, max(0.0, duration - 0.8))}
    out["x"] = _num(raw.get("x"), 960, 200, 1720)
    out["y"] = _num(raw.get("y"), 300, 140, 900)
    text = _shorten(str(raw.get("text") or raw.get("title") or ""), 60)
    if kind in ("tag", "stamp", "bigword", "caption", "speech"):
        if not text:
            return None
        out["text"] = text
        if kind == "tag" and raw.get("sub"):
            out["sub"] = _shorten(str(raw["sub"]), 36)
    if kind == "bigword":
        out["size"] = _num(raw.get("size"), 84, 50, 100)
    if kind in ("caption", "speech"):
        out["t1"] = _num(raw.get("t1"), out["t"] + 3, out["t"] + 0.8, duration)
    if kind == "caption":
        out["y"] = 150
    if kind == "speech":
        if n_chars == 0:
            return None
        out["c"] = int(_num(raw.get("c"), 0, 0, n_chars - 1))
        out["think"] = bool(raw.get("think"))
    if kind == "icon":
        if raw.get("kind") not in ICONS:
            return None
        out["kind"] = raw["kind"]
        out["s"] = _num(raw.get("s"), 1.0, 0.7, 1.6)
    if kind == "qlist":
        items = []
        for item in (raw.get("items") or [])[:4]:
            if isinstance(item, (list, tuple)) and len(item) >= 2 and str(item[1]).strip():
                mark = item[2] if len(item) > 2 and item[2] in ("check", "q", "x") else None
                items.append([_num(item[0], 0.3, 0, duration), _shorten(str(item[1]), 48), mark])
        if not items:
            return None
        out["items"] = items
        out["title"] = _shorten(str(raw.get("title") or ""), 36)
        out["x"], out["y"] = 650, 470
    if kind == "flow":
        if not (raw.get("a") and raw.get("b")):
            return None
        out["a"], out["b"] = _shorten(str(raw["a"]), 60), _shorten(str(raw["b"]), 60)
        out["t1"] = _num(raw.get("t1"), out["t"] + 1.7, out["t"] + 0.5, duration)
    return out


def sanitize_shot(raw: Any, duration: float) -> dict[str, Any] | None:
    """Validate one LLM-designed shot; None means unusable (caller falls back to the heuristic design)."""
    if not isinstance(raw, dict):
        return None
    chars = [c for c in (_sanitize_char(c, duration) for c in (raw.get("chars") or [])[:3]) if c]
    overlays = []
    for item in (raw.get("overlays") or [])[: MAX_OVERLAYS + 2]:
        cleaned = _sanitize_overlay(item, duration, len(chars))
        if cleaned:
            overlays.append(cleaned)
    if not overlays and not chars:
        return None
    # Never let two overlays pop in at the same instant; nudge later ones.
    seen: list[float] = []
    for o in sorted(overlays, key=lambda o: o["t"]):
        while any(abs(o["t"] - s) < 0.25 for s in seen) and o["t"] < duration - 0.8:
            o["t"] = round(o["t"] + 0.3, 2)
        seen.append(o["t"])
    return {
        "set": raw.get("set") if raw.get("set") in SETS else "plain",
        "mood": raw.get("mood") if raw.get("mood") in MOODS else "dusk",
        "chars": chars,
        "overlays": overlays[:MAX_OVERLAYS],
    }


def _prompt(title: str, shots: list[dict[str, Any]]) -> str:
    listing = "\n".join(f'{s["index"]}. ({s["duration"]:.1f}s) {s["text"]}' for s in shots)
    return f"""You design shots for a flat-vector cutout-animation explainer video titled "{title}".
Return ONLY JSON: {{"shots": [{{"i": <shot number>, "set": ..., "mood": ..., "chars": [...], "overlays": [...]}}]}} with one entry per shot below.
Frame is 1920x1080. Times are seconds from the start of that shot.
set: one of {list(SETS)}. mood: one of {list(MOODS)}.
chars (0-3 per shot): {{"n": one of {list(CHARS)}, "x": 300-1620, "s": 1.2, "pose": one of {list(POSES)}, "expr": one of {list(EXPRS)}, "flip": false, "talk": [[start,end]]}}.
overlays (1-3 per shot, each with "k" and "t"):
 tag {{x,y,"title","sub"}} name label (y 250-400, beside a character, not on the face); stamp {{x,y,"text"}} short red stamp;
 bigword {{x:960,y:200-450,"text","size"}} big key word, best with no characters; caption {{"text","t1"}} one-line subtitle;
 icon {{x,y,"kind": one of {list(ICONS)},"s"}} (y 300-550, x 400 or 1500); speech {{"c": char index,"text","t1","think"}} bubble;
 qlist {{"title","items":[[t,"text","check|q|x"]]}} short checklist (max 4 items, use with no characters); flow {{"a","b","t1"}} two cards "from -> to".
Rules: vary sets, moods and overlay kinds across shots; keep text under 50 characters; at most one big overlay per shot; never put two overlays at the same x,y.
Shots:
{listing}"""


def _extract_json(text: str) -> dict[str, Any] | None:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


async def build_spec(timing: Timing, title: str, llm: LLMCall | None = None) -> tuple[dict[str, Any], str]:
    """Return (spec, planner) where planner is 'llm', 'mixed' (some shots fell back) or 'heuristic'."""
    flat: list[dict[str, Any]] = []
    parts_groups: list[list[tuple[int, int]]] = []
    for pi, sentences in enumerate(timing):
        groups = group_shots(sentences)
        parts_groups.append(groups)
        for gi, (i0, i1) in enumerate(groups):
            text = " ".join(s["text"] for s in sentences[i0 : i1 + 1])
            flat.append({
                "index": len(flat) + 1, "part": pi, "group": gi, "range": (i0, i1), "text": text,
                "duration": sentences[i1]["t1"] - sentences[i0]["t0"],
            })

    designed: dict[int, dict[str, Any]] = {}
    if llm is not None and flat:
        for chunk_start in range(0, len(flat), 12):  # small chunks keep a local 8B model reliable
            chunk = flat[chunk_start : chunk_start + 12]
            try:
                data = _extract_json(await llm(_prompt(title, chunk)))
            except Exception:  # noqa: BLE001 - any LLM failure just means heuristic shots
                data = None
            for entry in (data or {}).get("shots", []) if data else []:
                if not isinstance(entry, dict):
                    continue
                try:
                    idx = int(entry.get("i"))
                except (TypeError, ValueError):
                    continue
                target = next((s for s in chunk if s["index"] == idx), None)
                cleaned = sanitize_shot(entry, target["duration"]) if target else None
                if cleaned:
                    designed[idx] = cleaned

    parts: list[dict[str, Any]] = [{"shots": []} for _ in timing]
    fallbacks = 0
    for shot in flat:
        design = designed.get(shot["index"])
        if design is None:
            design = heuristic_shot(shot["index"] - 1, shot["text"], shot["duration"])
            fallbacks += 1
        parts[shot["part"]]["shots"].append({"s": list(shot["range"]), **design})
    total = len(flat)
    planner = "heuristic" if llm is None or fallbacks == total else "llm" if fallbacks == 0 else "mixed"
    return {"title": title, "parts": parts}, planner
