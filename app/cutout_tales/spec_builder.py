"""Turn timed, spoken lines into a shot spec for tools/growkaz_cutout/scripts/spec_explainer.py.

Shot boundaries, who is on screen, where they stand, when their mouths move and where overlays go are all decided here
deterministically, so the cast never leaves the frame and overlays never land on faces. A local LLM (Ollama) only
chooses the creative parts per shot (set, mood, poses, expressions, which overlays to show); every answer is validated
and any shot the model gets wrong falls back to the deterministic design. Pure Python: no rendering libraries needed.
"""
from __future__ import annotations

import json
import re
from typing import Any, Awaitable, Callable

SETS = ("apt", "night", "office", "street", "stage", "dinner", "plain", "roof")
MOODS = ("dusk", "night", "day", "gold")
POSES = ("idle", "hips", "cross", "point", "shrug", "think", "wave", "up", "sad", "hold", "present")
EXPRS = ("neutral", "happy", "worried", "angry", "sly", "think", "sad", "shock")
ICONS = ("money", "bag", "house", "heart", "shield", "clock", "trophy", "scale", "question", "bill",
         "warning", "phone", "briefcase", "gear", "book", "lock", "handshake")
OVERLAY_KINDS = ("tag", "stamp", "bigword", "icon")  # others (captions, bubbles) are drawn by the renderer from the audio

MIN_SHOT_SECONDS = 3.0
MAX_SHOT_LINES = 3
MAX_OVERLAYS = 3

Timing = list[list[dict[str, Any]]]
Cast = dict[str, dict[str, Any]]
LLMCall = Callable[[str], Awaitable[str]]

_ICON_WORDS = {
    "money": ("money", "cash", "rich", "wealth", "income", "salary", "pay", "earn", "profit", "price", "cost", "dollar"),
    "house": ("home", "house", "family", "rent"),
    "heart": ("love", "care", "kind", "friend", "feel", "grateful", "forgive"),
    "shield": ("safe", "protect", "security", "emergency", "trust"),
    "clock": ("time", "hour", "midnight", "year", "wait", "deadline"),
    "trophy": ("win", "success", "best", "goal", "achieve"),
    "scale": ("fair", "balance", "choice", "decide", "compare"),
    "question": ("why", "how", "what", "wonder", "ask", "?"),
    "warning": ("danger", "risk", "warn", "problem", "mistake", "fear", "thief"),
    "book": ("learn", "story", "read", "school", "history", "know"),
    "briefcase": ("work", "job", "career", "business", "company", "boss"),
    "handshake": ("deal", "agree", "together", "partner", "team"),
    "lock": ("secret", "private", "locked", "hidden", "vault", "key"),
    "gear": ("system", "process", "build", "machine", "tool"),
    "phone": ("phone", "call", "message", "online", "app"),
}
_REVEAL_RE = re.compile(r"\b(door|doorway|behind (?:them|her|him|me|you)|footsteps?|stepped (?:in|out|forward)|emerged|appeared|creak\w*|shadow\w*)\b", re.I)
_TENSION_RE = re.compile(r"\b(midnight|dark|darkness|whisper\w*|secret\w*|silence|silent|shadow\w*|vault|key|creak\w*|alone|trapped|hunted|threat\w*|danger\w*)\b", re.I)
_STAMPS = (("accus", "ACCUSED"), ("thief", "THE THIEF"), ("stole", "STOLEN"), ("liar", "LIAR"), ("lied", "LIAR"), ("betray", "BETRAYED"),
           ("trapped", "TRAPPED"), ("caught", "CAUGHT"), ("secret", "SECRET"), ("guilty", "GUILTY"), ("won", "VICTORY"), ("saved", "SAVED"))
ENDINGS = {"continued": "TO BE CONTINUED", "end": "THE END"}
SHOT_KINDS = ("wide", "closeup", "reveal")
_SET_CYCLE = ("apt", "street", "office", "roof", "dinner", "night", "stage")
_MOOD_CYCLE = ("dusk", "day", "gold", "night")
_CLOSEUP_POSES = ("idle", "hips", "cross", "think", "sad", "hold", "shrug")
_POSE_CYCLE = ("present", "point", "hold", "hips")


class Layout:
    """Per-orientation geometry in the renderer's 1920x1080 world."""

    def __init__(self, orientation: str):
        self.vertical = orientation == "vertical"
        self.max_chars = 2 if self.vertical else 3
        self.scale = 1.05 if self.vertical else 1.25
        self.xs = {1: [960], 2: [825, 1095], 3: [520, 960, 1400]} if self.vertical is False else {1: [960], 2: [825, 1095]}
        if self.vertical:
            self.xs[3] = self.xs[2]
        self.close_scale = 1.5 if self.vertical else 1.6
        self.reveal_cx = 1120 if self.vertical else 960           # camera centre, so the door at the right edge stays in view
        self.door_x = 1250 if self.vertical else 1650
        self.reveal_xs = [975, 1110] if self.vertical else [560, 960]
        self.tag_y = 430 if self.vertical else 300
        self.top_y = 330 if self.vertical else 200
        self.stamp = (960, 820) if self.vertical else (1500, 700)

    def positions(self, n: int) -> list[tuple[float, bool]]:
        xs = self.xs[min(max(n, 1), self.max_chars)]
        return [(x, i == len(xs) - 1 and len(xs) > 1) for i, x in enumerate(xs)]  # right-most faces left


def group_shots(lines: list[dict[str, Any]]) -> list[tuple[int, int]]:
    """Group consecutive lines into shots of at least MIN_SHOT_SECONDS; a character's line is never merged with another speaker."""
    groups: list[tuple[int, int]] = []
    i, n = 0, len(lines)
    while i < n:
        j = i
        while (j < n - 1 and lines[j + 1]["who"] == lines[i]["who"] and (lines[j]["t1"] - lines[i]["t0"]) < MIN_SHOT_SECONDS
               and (j - i + 1) < MAX_SHOT_LINES):
            j += 1
        groups.append((i, j))
        i = j + 1
    if len(groups) > 1:
        a, b = groups[-1]
        if (lines[b]["t1"] - lines[a]["t0"]) < 1.5 and lines[a]["who"] == lines[groups[-2][1]]["who"]:
            groups[-2:] = [(groups[-2][0], b)]
    return groups


def _icon_for(text: str) -> str | None:
    lowered = text.lower()
    for kind, words in _ICON_WORDS.items():
        if any((re.search(rf"\b{re.escape(w)}", lowered) if w != "?" else "?" in lowered) for w in words):
            return kind
    return None


def _shorten(text: str, limit: int = 40) -> str:
    text = " ".join(str(text).split()).strip("“”\"' ")
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _num(value: Any, default: float, lo: float, hi: float) -> float:
    try:
        return max(lo, min(hi, float(value)))
    except (TypeError, ValueError):
        return default


class _Slots:
    """Fixed overlay slots, so overlays never collide with each other or sit on a face."""

    def __init__(self, layout: Layout, char_x: dict[str, float], fallback_x: float):
        self.layout, self.char_x, self.fallback_x = layout, char_x, fallback_x
        self.used: set[str] = set()

    def place(self, kind: str, ov: dict[str, Any]) -> dict[str, Any] | None:
        lay = self.layout
        if kind == "tag" and "mid" not in self.used:
            self.used.add("mid")
            return {**ov, "x": self.char_x.get(ov.get("who"), self.fallback_x), "y": lay.tag_y}
        if kind == "bigword" and "top" not in self.used:
            self.used.add("top")
            return {**ov, "x": 960, "y": lay.top_y, "size": min(ov.get("size", 84), 90 if lay.vertical else 100)}
        if kind == "icon":
            if lay.vertical:
                for zone, y in (("top", lay.top_y), ("mid", 480)):
                    if zone not in self.used:
                        self.used.add(zone)
                        return {**ov, "x": 960, "y": y, "s": 0.8}
            elif "side" not in self.used:
                self.used.add("side")
                return {**ov, "x": 280 if len(self.char_x) < 3 or min(self.char_x.values()) > 400 else 1650, "y": 450, "s": 1.1}
        if kind == "stamp" and "low" not in self.used:
            self.used.add("low")
            return {**ov, "x": lay.stamp[0], "y": lay.stamp[1], "size": 40 if lay.vertical else 36}
        return None


def _context(lines: list[dict[str, Any]], groups: list[tuple[int, int]], cast: Cast, layout: Layout) -> list[dict[str, Any]]:
    """Per shot: its lines, duration, on-screen speakers (carried across narration shots) and first-appearance flags."""
    speakers_all = [w for w in dict.fromkeys(l["who"] for l in lines) if not cast.get(w, {}).get("narrator", False)]
    narration = " ".join(l["text"] for l in lines if cast.get(l["who"], {}).get("narrator", False)).lower()

    def mentions(text: str) -> list[str]:
        return [w for w in speakers_all if re.search(rf"\b{re.escape(cast[w]['name'].lower())}\b", text.lower())]

    # protagonists first: the characters the narration talks about most, then by order of first speech
    order = sorted(speakers_all, key=lambda w: (-len(re.findall(rf"\b{re.escape(cast[w]['name'].lower())}\b", narration)), speakers_all.index(w)))
    present: list[str] = order[: layout.max_chars]
    shots, seen = [], set()
    for idx, (i0, i1) in enumerate(groups):
        sub = lines[i0 : i1 + 1]
        speakers = [w for w in dict.fromkeys(l["who"] for l in sub) if w in cast and not cast[w].get("narrator")]
        if speakers:
            present = speakers[: layout.max_chars]
            if len(present) < layout.max_chars and idx > 0 and len(speakers) == 1:  # keep the previous partner in frame
                prev = [w for w in shots[-1]["present"] if w not in present]
                present = (present + prev)[: layout.max_chars] if prev else present
        else:
            named = mentions(" ".join(l["text"] for l in sub))
            if named:
                present = (named + [w for w in present if w not in named])[: layout.max_chars]
        t0, t1 = sub[0]["t0"], sub[-1]["t1"]
        shots.append({
            "index": idx, "range": (i0, i1), "lines": sub, "t0": t0, "duration": t1 - t0, "present": list(present),
            "text": " ".join(l["text"] for l in sub), "new": [w for w in present if w not in seen],
            "speakers": speakers, "kind": "wide", "reveal_who": None, "tension": False, "stamp": None,
        })
        seen.update(present)
    _assign_kinds(shots, cast)
    return shots


def _assign_kinds(shots: list[dict[str, Any]], cast: Cast) -> None:
    """Deterministic cinematography: one reveal at most, close-ups on emotional single-speaker lines, tension and stamps from the words."""
    revealed = False
    last_stamp = -9
    for i, sh in enumerate(shots):
        nxt = shots[i + 1] if i + 1 < len(shots) else None
        sh["tension"] = bool(_TENSION_RE.search(sh["text"]))
        cand = nxt["speakers"][0] if nxt and nxt["speakers"] else None
        sh["can_reveal"] = bool(cand and not sh["speakers"] and i > 0 and [w for w in sh["present"] if w != cand])
        sh["reveal_candidate"] = cand if sh["can_reveal"] else None
        if sh["can_reveal"] and not revealed and _REVEAL_RE.search(sh["text"]):
            sh["kind"], sh["reveal_who"], sh["tension"], revealed = "reveal", sh["reveal_candidate"], True, True
        sh["can_closeup"] = len(sh["speakers"]) == 1
        prev = shots[i - 1] if i else None
        if sh["kind"] == "wide" and sh["can_closeup"] and not (prev and prev["kind"] == "closeup"):
            text = sh["text"].rstrip("”\" ")
            if text.endswith(("?", "!")) or i == len(shots) - 1 or (prev and prev["kind"] == "reveal"):
                sh["kind"] = "closeup"
        low = sh["text"].lower()
        stamp = next((label for key, label in _STAMPS if key in low), None)
        if stamp and i - last_stamp >= 4 and sh["kind"] != "reveal":
            sh["stamp"], last_stamp = stamp, i


def _chars(shot: dict[str, Any], cast: Cast, layout: Layout, poses: dict[str, str] | None = None, exprs: dict[str, str] | None = None) -> list[dict[str, Any]]:
    who_list = list(shot["present"]) or [w for w, c in cast.items() if c.get("char")][:1]
    kind = shot["kind"]
    if kind == "closeup":
        focus = max(who_list, key=lambda w: sum(1 for l in shot["lines"] if l["who"] == w)) if shot["speakers"] else who_list[0]
        who_list, places, scale = [focus], [(960, False)], layout.close_scale
    elif kind == "reveal":
        who_list = [w for w in who_list if w != shot["reveal_who"]][:2]
        places, scale = [(x, False) for x in layout.reveal_xs[: len(who_list)]], layout.scale
    else:
        places, scale = layout.positions(len(who_list)), layout.scale
    out = []
    for k, (who, (x, flip)) in enumerate(zip(who_list, places)):
        lines = [l for l in shot["lines"] if l["who"] == who]
        talk = [[round(max(0.05, l["t0"] - shot["t0"] + 0.05), 2), round(max(0.3, l.get("speech_end", l["t1"]) - shot["t0"]), 2)] for l in lines]
        text = lines[0]["text"] if lines else ""
        expr = (exprs or {}).get(who) or ("sly" if kind == "closeup" and shot["tension"] and lines else
                                         "think" if text.endswith("?") else "angry" if text.endswith("!") else "worried" if shot["tension"] else "neutral")
        pose = (poses or {}).get(who) or (_POSE_CYCLE[(shot["index"] + k) % len(_POSE_CYCLE)] if lines and kind != "closeup" else "hips" if kind == "closeup" and lines else "idle")
        if kind == "closeup" and pose not in _CLOSEUP_POSES:  # outstretched arms at 1.5x would leave the frame
            pose = "hips"
        out.append({"n": cast[who]["char"], "who": who, "x": x, "s": scale, "pose": pose, "expr": expr, "flip": flip, "talk": talk})
    return out


def _finish(design: dict[str, Any], shot: dict[str, Any], cast: Cast, layout: Layout, ending: str) -> dict[str, Any]:
    """Shared tail: camera centre, tension, reveal, stamps and the closing card, applied to heuristic and AI-designed shots."""
    kind, dark = shot["kind"], 0.0
    if kind == "reveal":
        design["cx"], dark = layout.reveal_cx, 0.38
        design["reveal"] = {"n": cast[shot["reveal_who"]]["char"], "x": layout.door_x, "s": layout.scale}
    else:
        design["cx"] = 960
    if shot["tension"]:
        dark = max(dark, 0.42 if kind == "closeup" else 0.3)
        if design["mood"] in ("day", "gold"):
            design["mood"] = "night"
    if dark:
        design["dark"] = dark
    used = {o["k"] for o in design["overlays"]}
    slots = _Slots(layout, {}, 960)
    slots.used = {"top", "mid", "side"}  # only the low slot is free for stamps
    overlays = [o for o in design["overlays"]]
    final_stamp = ENDINGS.get(ending) if shot.get("last") else None
    text = final_stamp or shot.get("stamp")
    if text and "stamp" not in used:
        placed = slots.place("stamp", {"k": "stamp", "t": round(max(0.6, shot["duration"] * (0.5 if final_stamp else 0.55)), 2), "text": text})
        if placed:
            overlays.append(placed)
    elif final_stamp:  # the closing card always wins over any other stamp in the last shot
        overlays = [o for o in overlays if o["k"] != "stamp"]
        overlays.append({"k": "stamp", "t": round(max(0.6, shot["duration"] * 0.5), 2), "text": final_stamp, "x": layout.stamp[0], "y": layout.stamp[1], "size": 40 if layout.vertical else 36})
    design["overlays"] = overlays
    return design


def heuristic_shot(shot: dict[str, Any], cast: Cast, layout: Layout, ending: str = "none") -> dict[str, Any]:
    idx = shot["index"]
    chars = _chars(shot, cast, layout)
    slots = _Slots(layout, {c["who"]: c["x"] for c in chars}, chars[0]["x"] if chars else 960)
    overlays: list[dict[str, Any]] = []
    if shot["kind"] != "closeup":
        for who in shot["new"][:1]:
            if who in {c["who"] for c in chars}:
                o = slots.place("tag", {"k": "tag", "t": 0.3, "text": cast[who]["name"].upper(), "who": who})
                if o:
                    overlays.append(o)
    icon = _icon_for(shot["text"]) if shot["kind"] == "wide" else None
    if icon:
        o = slots.place("icon", {"k": "icon", "t": 0.9, "kind": icon})
        if o:
            overlays.append(o)
    design = {"set": _SET_CYCLE[(idx // 2) % len(_SET_CYCLE)], "mood": _MOOD_CYCLE[(idx // 2) % len(_MOOD_CYCLE)], "chars": chars, "overlays": overlays}
    return _finish(design, shot, cast, layout, ending)


def sanitize_shot(raw: Any, shot: dict[str, Any], cast: Cast, layout: Layout, ending: str = "none") -> dict[str, Any] | None:
    """Merge one LLM-designed shot over the deterministic geometry. None means unusable (caller uses the heuristic)."""
    if not isinstance(raw, dict):
        return None
    names = {w: w for w in cast}
    names.update({c["name"].upper(): w for w, c in cast.items()})
    shot = dict(shot)  # the model may change the shot type and tension; the planner's limits still apply
    want = raw.get("shot")
    if want == "closeup" and shot["can_closeup"]:
        shot["kind"] = "closeup"
    elif want == "wide":
        shot["kind"] = "wide"
    elif want == "reveal" and shot.get("can_reveal") and shot["kind"] == "reveal":
        shot["kind"] = "reveal"   # a reveal needs a door scene the planner already validated, and at most one per video
    if shot["kind"] == "closeup" and not shot["can_closeup"]:
        shot["kind"] = "wide"
    if isinstance(raw.get("tension"), bool):
        shot["tension"] = raw["tension"] or shot["kind"] == "reveal"

    def norm(mapping: Any, allowed: tuple[str, ...]) -> dict[str, str]:
        out: dict[str, str] = {}
        if isinstance(mapping, dict):
            for k, v in mapping.items():
                who = names.get(str(k).upper())
                if who and v in allowed:
                    out[who] = v
        return out

    chars = _chars(shot, cast, layout, norm(raw.get("poses"), POSES), norm(raw.get("expressions"), EXPRS))
    duration = shot["duration"]
    slots = _Slots(layout, {c["who"]: c["x"] for c in chars}, chars[0]["x"] if chars else 960)
    overlays: list[dict[str, Any]] = []
    for item in (raw.get("overlays") or [])[: MAX_OVERLAYS + 2]:
        if not isinstance(item, dict) or item.get("k") not in OVERLAY_KINDS or (shot["kind"] == "closeup" and item["k"] == "tag"):
            continue
        kind = item["k"]
        base: dict[str, Any] = {"k": kind, "t": round(_num(item.get("t"), 0.4, 0.2, max(0.2, duration - 0.9)), 2)}
        text = _shorten(item.get("text") or item.get("title") or "", 22 if kind == "bigword" else 26)
        if kind in ("tag", "stamp", "bigword"):
            if not text:
                continue
            base["text"] = text.upper() if kind != "tag" else text
        if kind == "tag":
            base["who"] = names.get(str(item.get("who", "")).upper())
            if base["who"] not in {c["who"] for c in chars}:
                continue
        if kind == "bigword":
            base["size"] = _num(item.get("size"), 84, 50, 100)
        if kind == "icon":
            if item.get("kind") not in ICONS:
                continue
            base["kind"] = item["kind"]
        placed = slots.place(kind, base)
        if placed:
            overlays.append(placed)
    overlays = overlays[:MAX_OVERLAYS]
    seen: list[float] = []
    for o in sorted(overlays, key=lambda o: o["t"]):  # never pop two overlays in at once
        while any(abs(o["t"] - s) < 0.3 for s in seen) and o["t"] < duration - 0.9:
            o["t"] = round(o["t"] + 0.35, 2)
        seen.append(o["t"])
    if not overlays and not shot.get("stamp") and not shot.get("last"):
        return None
    design = {"set": raw.get("set") if raw.get("set") in SETS else "plain",
              "mood": raw.get("mood") if raw.get("mood") in MOODS else "dusk", "chars": chars, "overlays": overlays}
    return _finish(design, shot, cast, layout, ending)


def _prompt(title: str, shots: list[dict[str, Any]], cast: Cast, layout: Layout) -> str:
    people = ", ".join(c["name"] for c in cast.values() if not c.get("narrator")) or "(none; a host narrates)"
    listing = "\n".join(
        f'{s["index"] + 1}. ({s["duration"]:.1f}s) on screen: {", ".join(cast[w]["name"] for w in s["present"]) or "nobody"}. '
        f'[planner suggests: {s["kind"]}{", tense" if s["tension"] else ""}] '
        + " / ".join(f'{cast[l["who"]]["name"]}: {l["text"]}' if l["who"] in cast else l["text"] for l in s["lines"])
        for s in shots
    )
    return f"""You art-direct shots for a flat-vector cutout-animation {"vertical reel" if layout.vertical else "video"} titled "{title}".
Characters: {people}. Return ONLY JSON: {{"shots": [{{"i": <shot number>, "set": ..., "mood": ..., "shot": "wide|closeup", "tension": true|false, "poses": {{"NAME": pose}}, "expressions": {{"NAME": expression}}, "overlays": [...]}}]}}, one entry per shot.
set: one of {list(SETS)}. mood: one of {list(MOODS)} (night for tension, gold for warmth, day for neutral, dusk for sadness).
shot: "closeup" frames one speaking character large, for an emotional peak or a threat (only valid when exactly one character speaks); otherwise "wide". Do not use closeup twice in a row.
tension: true darkens the shot, for fear, secrets, danger and the moments before a reveal.
poses: {list(POSES)}. expressions: {list(EXPRS)}. Use them to show how each on-screen character feels at that moment.
overlays (0-3 per shot; positions are automatic, give only these fields):
 tag {{"k":"tag","t":0.3,"text":"NAME","who":"NAME"}}  a character's name when first introduced (never invent a role; not on closeups);
 stamp {{"k":"stamp","t":seconds,"text":"ACCUSED"}}  a short dramatic stamp at a key beat, at most two in the whole video;
 bigword {{"k":"bigword","t":seconds,"text":"$1,000"}}  one key word or number;
 icon {{"k":"icon","t":seconds,"kind": one of {list(ICONS)}}}.
Rules: text under 20 characters; vary sets, moods and overlays across shots; spoken words are already shown as captions, so do not repeat them.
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


async def build_spec(timing: Timing, title: str, cast: Cast, llm: LLMCall | None = None, *, orientation: str = "vertical", ending: str = "none") -> tuple[dict[str, Any], str]:
    """Return (spec, planner); planner is 'llm', 'mixed' (some shots fell back) or 'heuristic'."""
    layout = Layout(orientation)
    parts: list[dict[str, Any]] = []
    total = fallbacks = 0
    for lines in timing:
        groups = group_shots(lines)
        shots = _context(lines, groups, cast, layout)
        if shots:
            shots[-1]["last"] = True
        designed: dict[int, dict[str, Any]] = {}
        if llm is not None and shots:
            for start in range(0, len(shots), 10):  # small chunks keep a local 8B model reliable
                chunk = shots[start : start + 10]
                try:
                    data = _extract_json(await llm(_prompt(title, chunk, cast, layout)))
                except Exception:  # noqa: BLE001 - any LLM failure just means heuristic shots
                    data = None
                for entry in (data or {}).get("shots", []) if data else []:
                    try:
                        target = next((s for s in chunk if s["index"] + 1 == int(entry.get("i"))), None)
                    except (TypeError, ValueError, AttributeError):
                        continue
                    cleaned = sanitize_shot(entry, target, cast, layout, ending) if target else None
                    if cleaned:
                        designed[target["index"]] = cleaned
        out = []
        for shot in shots:
            design = designed.get(shot["index"])
            total += 1
            if design is None:
                design, fallbacks = heuristic_shot(shot, cast, layout, ending), fallbacks + 1
            out.append({"s": list(shot["range"]), **design})
        parts.append({"shots": out})
    planner = "heuristic" if llm is None or fallbacks == total else "llm" if fallbacks == 0 else "mixed"
    spec = {"title": title, "orientation": orientation, "parts": parts,
            "colors": {w: list(c["color"]) for w, c in cast.items()}}
    return spec, planner
