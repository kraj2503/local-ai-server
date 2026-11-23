import re

from app.schemas.memory_candidate import (
    MemoryCandidate,
    MemoryDecision,
)

_TRIVIAL_EXACT = {
    "hi",
    "hello",
    "hey",
    "hello again",
    "hi again",
    "hey again",
    "hello there",
    "hi there",
    "hey there",
    "hello ai",
    "hey ai",
    "hi ai",
    "good morning",
    "good afternoon",
    "good evening",
    "how are you",
    "how are you doing",
    "what is up",
    "whats up",
    "what s up",
    "thanks",
    "thank you",
    "thanks again",
    "okay",
    "ok",
    "got it",
    "understood",
    "bye",
    "goodbye",
    "see you",
    "see you later",
}

_TRIVIAL_WRAPPER = re.compile(
    r"^(?:(?:the )?user "
    r"(?:said|says|sent|wrote|typed|greeted with) )?"
    r"(?:hi|hello|hey)"
    r"(?: (?:again|there|ai|assistant))?$"
)

TEMPORARY_ACTION_PATTERNS = (
    r"\bremind me\b",
    r"\bnotify me\b",
    r"\balert me\b",
    r"\bin \d+\s+(?:minutes?|mins?|hours?|days?)\b",
    r"\btomorrow at\b",
    r"\bschedule\b",
    r"\bset (?:a )?reminder\b",
)

def is_trivial_conversation(text: str) -> bool:
    """Identify greetings and low-information social acknowledgements."""

    normalized = re.sub(r"\s+", " ", text.casefold()).strip()
    normalized = re.sub(r"[.!?,;:…]+$", "", normalized).strip()
    normalized = re.sub(r"[\W_]+", " ", normalized).strip()

    return (
        normalized in _TRIVIAL_EXACT
        or _TRIVIAL_WRAPPER.fullmatch(normalized) is not None
    )


class MemoryPolicy:
    """Application-enforced policy for durable long-term memories."""

    SAFE_CATEGORIES = {
        "general",
        "preferences",
        "hardware",
        "software",
        "projects",
        "workflow",
        "goals",
        "skills",
        "technology",
    }

    SENSITIVE_CATEGORIES = {
        "health",
        "medical",
        "financial",
        "finance",
        "religion",
        "politics",
        "political",
        "sexuality",
        "sexual_orientation",
        "legal",
        "biometric",
        "precise_location",
        "credentials",
    }

    SENSITIVE_TERMS = (
        "medical diagnosis",
        "medical condition",
        "prescription",
        "medication",
        "mental health",
        "bank account",
        "credit card",
        "salary",
        "income",
        "debt",
        "religious belief",
        "political belief",
        "sexual orientation",
        "exact home address",
        "passport number",
        "social security number",
    )

    SECRET_PATTERNS = (
        re.compile(
            r"(?i)\b(password|passwd|api[_ -]?key|access[_ -]?token|"
            r"refresh[_ -]?token|client[_ -]?secret)\s*[:=]\s*\S+"
        ),
        re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]{12,}"),
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    )

    def evaluate(
        self,
        candidate: MemoryCandidate,
    ) -> tuple[MemoryDecision, str]:

        content = candidate.content.strip()
        normalized_category = candidate.category.strip().lower()
        normalized_content = content.lower()

        # Never store credentials or private keys.
        for pattern in self.SECRET_PATTERNS:
            if pattern.search(content):
                return (
                    MemoryDecision.BLOCK,
                    "Content appears to contain a credential or secret.",
                )

        # Greetings and acknowledgements are not durable memories.
        if is_trivial_conversation(content):
            return (
                MemoryDecision.BLOCK,
                "Transient greeting or small talk is not long-term memory.",
            )
        if any(
            re.search(pattern, candidate.content, re.IGNORECASE)
            for pattern in TEMPORARY_ACTION_PATTERNS
        ):
            return MemoryDecision.BLOCK, "Temporary action, not durable memory."

        # Sensitive categories always require approval.
        if normalized_category in self.SENSITIVE_CATEGORIES:
            return (
                MemoryDecision.ASK,
                "This memory belongs to a sensitive information category.",
            )

        if normalized_category not in self.SAFE_CATEGORIES:
            return (
                MemoryDecision.ASK,
                "Unrecognized memory category requires approval.",
            )

        if any(term in normalized_content for term in self.SENSITIVE_TERMS):
            return (
                MemoryDecision.ASK,
                "This memory may contain sensitive personal information.",
            )

        if candidate.decision == MemoryDecision.BLOCK:
            return (
                MemoryDecision.BLOCK,
                "The extractor flagged this candidate as prohibited.",
            )

        if candidate.decision == MemoryDecision.ASK:
            return (
                MemoryDecision.ASK,
                "The extractor flagged this candidate for review.",
            )

        if candidate.decision != MemoryDecision.SAVE:
            return (
                MemoryDecision.ASK,
                "The candidate does not have an approved save decision.",
            )

        return (
            MemoryDecision.SAVE,
            "Ordinary durable information approved by memory policy.",
        )
