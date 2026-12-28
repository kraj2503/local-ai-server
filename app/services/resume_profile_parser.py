"""Turn the user's own master-resume text into structured career-profile entries.

Deterministic and verbatim: every string written to the profile is a (re-joined) line of the
source text. Nothing is paraphrased, scored or invented. ``merge_into_profile`` only fills
sections that are empty or that lack substantive content; existing structured data wins and
differences are reported so the user can decide.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
_DASH = r"[\u2013\u2014-]"
_RANGE = re.compile(rf"(?P<start>{_MON}\s+\d{{4}})\s*{_DASH}\s*(?P<end>Present|{_MON}\s+\d{{4}})\s*$")
_LOCATION = re.compile(r"^(?P<org>.*\S)\s+(?P<loc>[A-Z][A-Za-z.]+(?:\s[A-Z][A-Za-z.]+)?,\s*[A-Z]{2,3})$")
_HEADINGS = {
    "summary": "summary", "professional summary": "summary",
    "experience": "experience", "work experience": "experience",
    "projects": "projects",
    "technical skills": "skills", "skills": "skills",
    "certifications & courses": "certifications", "certifications": "certifications",
    "education": "education",
}
_BULLET = re.compile(r"^\s*[\u2022\u25cf\u25aa\-*]\s+")


def _month_date(text: str) -> date | None:
    match = re.match(rf"({_MON})\s+(\d{{4}})", text.strip())
    if not match:
        return None
    month = _MONTHS.get(match.group(1)[:3].lower())
    return date(int(match.group(2)), month, 1) if month else None


def _split_commas(text: str) -> list[str]:
    """Split on commas that are not inside parentheses."""
    parts, depth, current = [], 0, []
    for char in text:
        depth += char == "("
        depth -= char == ")" and depth > 0
        if char == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def _sections(text: str) -> tuple[list[str], dict[str, list[str]]]:
    header: list[str] = []
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        key = _HEADINGS.get(line.strip().casefold())
        if key and key not in sections:
            current = sections.setdefault(key, [])
            continue
        (current if current is not None else header).append(line.strip())
    return header, sections


def _org_location(line: str) -> tuple[str, str | None]:
    match = _LOCATION.match(line.strip())
    return (match.group("org").strip(), match.group("loc").strip()) if match else (line.strip(), None)


def _bullets_until(lines: list[str], index: int, stop) -> tuple[list[str], int]:
    """Collect bullet items (re-joining wrapped lines) starting at ``index``."""
    bullets: list[str] = []
    while index < len(lines) and not stop(lines[index]):
        line = lines[index]
        if _BULLET.match(line):
            bullets.append(_BULLET.sub("", line).strip())
        elif bullets:
            bullets[-1] += " " + line.strip()
        index += 1
    return bullets, index


def _parse_experience(lines: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        match = _RANGE.search(lines[index])
        if not match or _BULLET.match(lines[index]):
            index += 1
            continue
        title = lines[index][: match.start()].strip()
        end_text = match.group("end")
        entry: dict[str, Any] = {
            "title": title, "start_date": _month_date(match.group("start")),
            "is_current": end_text.casefold() == "present",
            "end_date": None if end_text.casefold() == "present" else _month_date(end_text),
        }
        index += 1
        if index < len(lines) and not _BULLET.match(lines[index]):
            entry["company"], entry["location"] = _org_location(lines[index])
            index += 1
        bullets, index = _bullets_until(lines, index, lambda l: bool(_RANGE.search(l)) and not _BULLET.match(l))
        entry["achievements"] = bullets
        if entry.get("company") and title:
            entries.append(entry)
    return entries


_PROJECT_HEAD = re.compile(rf"^(?P<name>.+?)\s*\|\s*(?P<tech>.+?)(?:\s+(?P<date>{_MON}\s+\d{{4}}))?\s*$")


def _parse_projects(lines: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        match = None if _BULLET.match(line) else _PROJECT_HEAD.match(line)
        if not match:
            index += 1
            continue
        index += 1
        bullets, index = _bullets_until(
            lines, index, lambda l: not _BULLET.match(l) and bool(_PROJECT_HEAD.match(l)) and "|" in l,
        )
        entries.append({
            "name": match.group("name").strip(),
            "technologies": _split_commas(match.group("tech")),
            "outcomes": bullets,
        })
    return entries


def _parse_skill_groups(lines: list[str]) -> list[dict[str, Any]]:
    groups: list[tuple[str, str]] = []
    for line in lines:
        match = re.match(r"^([A-Z][^:]{1,60}):\s*(.*)$", line)
        if match:
            groups.append((match.group(1).strip(), match.group(2).strip()))
        elif groups:
            label, items = groups[-1]
            groups[-1] = (label, f"{items} {line.strip()}".strip())
    return [{"label": label, "items": _split_commas(items)} for label, items in groups if items]


def _parse_certifications(lines: list[str]) -> list[dict[str, Any]]:
    joined: list[tuple[str, str]] = []
    for line in lines:
        match = re.match(r"^([A-Z][^:]{1,60}):\s*(.*)$", line)
        if match:
            joined.append((match.group(1).strip(), match.group(2).strip()))
        elif joined:
            label, items = joined[-1]
            joined[-1] = (label, f"{items} {line.strip()}".strip())
    certs: list[dict[str, Any]] = []
    for label, items in joined:
        # "Google: ..." names an issuer; "Engineering & Data Science: ..." is only a category.
        issuer = label if "&" not in label and len(label.split()) <= 2 else None
        certs.extend({"name": name, "issuer": issuer} for name in _split_commas(items))
    return certs


def _parse_education(lines: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        institution, location = _org_location(lines[index])
        entry: dict[str, Any] = {"institution": institution, "location": location}
        index += 1
        if index < len(lines):
            detail = re.sub(rf"\s+(\d{{4}})\s*{_DASH}\s*(\d{{4}})\s*$", "", lines[index])
            years = re.search(rf"(\d{{4}})\s*{_DASH}\s*(\d{{4}})\s*$", lines[index])
            parts = [p.strip() for p in detail.split("|")]
            degree_part = parts[0]
            match = re.match(r"^(?P<degree>.+?)\s+in\s+(?P<field>.+)$", degree_part)
            entry["degree"] = match.group("degree") if match else degree_part
            entry["field_of_study"] = match.group("field") if match else None
            entry["grade"] = parts[1] if len(parts) > 1 else None
            entry["years"] = (int(years.group(1)), int(years.group(2))) if years else None
            index += 1
        entries.append(entry)
    return entries


def parse_master_resume(text: str) -> dict[str, Any]:
    """Parse ``text`` into raw section data. Missing sections are simply absent."""
    _, sections = _sections(text)
    parsed: dict[str, Any] = {}
    if "summary" in sections:
        parsed["professional_summary"] = " ".join(sections["summary"])
    if "experience" in sections:
        parsed["work_experience"] = _parse_experience(sections["experience"])
    if "projects" in sections:
        parsed["projects"] = _parse_projects(sections["projects"])
    if "skills" in sections:
        parsed["skill_groups"] = _parse_skill_groups(sections["skills"])
    if "certifications" in sections:
        parsed["certifications"] = _parse_certifications(sections["certifications"])
    if "education" in sections:
        parsed["education"] = _parse_education(sections["education"])
    return parsed


def _has_substance(entries: list[dict[str, Any]], *keys: str) -> bool:
    return any(entry.get(key) for entry in entries or [] if isinstance(entry, dict) for key in keys)


def _normalise_case(value: str | None) -> str | None:
    value = (value or "").strip()
    return value[:1].upper() + value[1:] if value else None


def merge_into_profile(profile: dict[str, Any], parsed: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Return (new_profile, notes). Existing substantive structured data is never overwritten."""
    merged = dict(profile)
    notes: list[str] = []

    if parsed.get("professional_summary") and not (merged.get("professional_summary") or "").strip():
        merged["professional_summary"] = parsed["professional_summary"]
        notes.append("summary filled from master resume")
    headline = _normalise_case(merged.get("professional_headline"))
    if headline != merged.get("professional_headline"):
        merged["professional_headline"] = headline
        notes.append("headline capitalised (wording unchanged)")

    existing_work = list(merged.get("work_experience") or [])
    if parsed.get("work_experience") and not _has_substance(existing_work, "achievements", "technologies"):
        carried = existing_work[0] if existing_work else {}
        entries = []
        for entry in parsed["work_experience"]:
            entries.append({
                "company": entry["company"], "title": entry["title"], "location": entry.get("location"),
                "employment_type": carried.get("employment_type") if carried.get("company", "").split()[0:1] == entry["company"].split()[0:1] else None,
                "start_date": entry["start_date"], "end_date": entry["end_date"], "is_current": entry["is_current"],
                "summary": None, "achievements": entry["achievements"], "technologies": [],
            })
        merged["work_experience"] = entries
        notes.append(f"{len(entries)} work-experience entries filled from master resume")

    if parsed.get("projects") and not _has_substance(merged.get("projects") or [], "outcomes", "description"):
        merged["projects"] = [
            {"name": p["name"], "technologies": p["technologies"], "outcomes": p["outcomes"]} for p in parsed["projects"]
        ]
        notes.append(f"{len(merged['projects'])} projects filled from master resume")

    if parsed.get("skill_groups") and not merged.get("skill_groups"):
        merged["skill_groups"] = parsed["skill_groups"]
        existing = [str(s) for s in merged.get("skills") or []]
        seen = {s.casefold() for s in existing}
        flat = [item for group in parsed["skill_groups"] for item in group["items"]]
        # Exact wording from the resume replaces lower-cased duplicates of the same skill.
        canonical = {re.sub(r"[^a-z0-9+#]", "", s.casefold()): s for s in flat}
        skills = [canonical.pop(re.sub(r"[^a-z0-9+#]", "", s.casefold()), s) for s in existing]
        skills += [s for s in flat if s.casefold() not in {x.casefold() for x in skills}]
        merged["skills"] = skills[:300]
        notes.append(f"{len(parsed['skill_groups'])} skill groups filled; flat skills now {len(merged['skills'])}")

    if parsed.get("certifications") and not (merged.get("certifications") or []):
        merged["certifications"] = [{"name": c["name"], "issuer": c.get("issuer")} for c in parsed["certifications"]]
        notes.append(f"{len(merged['certifications'])} certifications filled from master resume")

    for entry in parsed.get("education") or []:
        match = next((e for e in merged.get("education") or []
                      if str(e.get("institution", "")).casefold() == str(entry["institution"]).casefold()), None)
        if match is None and not merged.get("education"):
            merged["education"] = [{k: v for k, v in entry.items() if k != "years"}]
            notes.append("education filled from master resume")
        elif match is not None and match["institution"] != entry["institution"]:
            match["institution"] = entry["institution"]  # same name, resume capitalisation
            notes.append("institution capitalisation taken from master resume")
        if match is not None and entry.get("grade") and entry["grade"] != match.get("grade"):
            notes.append(
                f"CONFLICT kept profile grade {match.get('grade')!r}; master resume says {entry['grade']!r}"
            )
    return merged, notes
