"""Role-title matching that understands common spelling variants of the same role.

"Full Stack Developer", "Full-Stack Engineer" and "fullstack developer" are one role;
"AI", "ML", "GenAI" and "LLM" engineer titles are treated as one family. The check is
deliberately about *discovery recall*: the deterministic profile match still scores
each saved listing afterwards.
"""

from __future__ import annotations

import re

_PHRASES = (
    (r"\bfull[\s\-]?stack\b", "fullstack"),
    (r"\bfront[\s\-]?end\b", "frontend"),
    (r"\bback[\s\-]?end\b", "backend"),
    (r"\bmachine[\s\-]learning\b", "ml"),
    (r"\bartificial[\s\-]intelligence\b", "ai"),
    (r"\ba\.i\.?(?=\s|$)", "ai"),
    (r"\bgen[\s\-]?ai\b", "genai"),
    (r"\bgenerative[\s\-]ai\b", "genai"),
    (r"\blarge[\s\-]language[\s\-]models?\b", "llm"),
    (r"\bllms\b", "llm"),
    (r"\bsoftware[\s\-]development[\s\-]engineer\b", "software engineer"),
    (r"\bsde\b", "software engineer"),
    (r"\bswe\b", "software engineer"),
    (r"\bprogrammer\b", "developer"),
)

# Tokens that are interchangeable when a preferred title is compared to a vacancy title.
_FAMILIES = (
    {"ai", "ml", "genai", "llm", "nlp"},
    {"engineer", "developer"},
    {"fullstack", "full-stack"},
)

_GENERIC = {"senior", "junior", "lead", "staff", "principal", "associate", "intern", "the", "and", "of", "for", "a"}
_ROLE_WORDS = {"engineer", "developer"}
_SOFTWARE_FLAVOURS = {
    "software", "fullstack", "backend", "frontend", "web", "python", "java", "javascript",
    "typescript", "react", "node", "golang", "ios", "android",
}
# Titles that share role words with the profile but are not engineering vacancies.
_EXCLUDED_TITLE = re.compile(
    r"\b(staff|principal|distinguished|vice president|sales|account (?:executive|manager)|marketing|recruit\w*|talent|manager|director|head of|vp|"
    r"counsel|legal|finance|accountant|designer|partnerships?|customer success|solutions? (?:architect|engineer)|"
    r"architect|technical writer|fellow(?:s|ship)?|it systems|support engineer|hardware|mechanical|electrical|"
    r"field|sourcer|coordinator|analyst|scientist|researcher)\b",
    re.I,
)


def normalize_role_text(value: str | None) -> str:
    text = (value or "").casefold()
    for pattern, replacement in _PHRASES:
        text = re.sub(pattern, replacement, text)
    return " ".join(re.findall(r"[a-z0-9+#.]+", text))


def _family(token: str) -> set[str]:
    for family in _FAMILIES:
        if token in family:
            return family
    return {token}


def title_matches_preferences(title: str | None, preferred_titles: list[str]) -> bool:
    """True when a vacancy title plausibly belongs to one of the preferred roles."""
    normalized = normalize_role_text(title)
    if not normalized or _EXCLUDED_TITLE.search(normalized):
        return False
    title_tokens = set(normalized.split())
    for preferred in preferred_titles:
        wanted = [t for t in normalize_role_text(preferred).split() if t not in _GENERIC and len(t) > 1]
        if not wanted:
            continue
        specific = [t for t in wanted if t not in _ROLE_WORDS]
        if set(specific) <= {"software"} and title_tokens & _ROLE_WORDS and title_tokens & _SOFTWARE_FLAVOURS:
            return True
        if specific:
            hits = sum(1 for token in specific if _family(token) & title_tokens)
            if hits / len(specific) >= 0.5 and (
                title_tokens & _ROLE_WORDS or "engineer" in normalized or "developer" in normalized
                or hits == len(specific)
            ):
                # "software" alone is broad: demand a role word next to it.
                if set(specific) <= {"software"} and not (title_tokens & _ROLE_WORDS):
                    continue
                return True
        elif title_tokens & _ROLE_WORDS and title_tokens & _SOFTWARE_FLAVOURS:
            return True
    return False


_SENIOR = re.compile(r"\b(senior|sr|lead|ii|iii|iv|3|4|5)\b", re.I)


def seniority_rank(title: str | None) -> int:
    """0 for entry/mid titles, 1 for senior-looking ones (used to order, not to drop)."""
    return 1 if _SENIOR.search(title or "") else 0
