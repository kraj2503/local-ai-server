import re

from app.schemas.memory_candidate import (
    MemoryCandidate,
    MemoryDecision,
)


class MemoryPolicy:
    """
    Application-enforced policy for long-term memory.

    The extractor proposes candidates. This class independently
    decides whether they can be saved, require approval, or must
    be rejected.
    """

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

        # Sensitive information requires approval even if
        # the extractor incorrectly labels it as ordinary.
        if any(term in normalized_content for term in self.SENSITIVE_TERMS):
            return (
                MemoryDecision.ASK,
                "This memory may contain sensitive personal information.",
            )

        # Respect the extractor's conservative decisions.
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
