from app.memory.policy import MemoryPolicy
from app.schemas.memory_candidate import (
    MemoryCandidate,
    MemoryDecision,
)


def main():
    policy = MemoryPolicy()

    candidates = [
        MemoryCandidate(
            content="My home server runs on a Dell G5.",
            category="hardware",
            importance=0.9,
            decision=MemoryDecision.SAVE,
        ),
        MemoryCandidate(
            content="I have a medical diagnosis.",
            category="general",
            importance=0.8,
            decision=MemoryDecision.SAVE,
        ),
        MemoryCandidate(
            content="My API key is: abc123secretvalue",
            category="general",
            importance=0.9,
            decision=MemoryDecision.SAVE,
        ),
        MemoryCandidate(
            content="I might prefer another programming language.",
            category="preferences",
            importance=0.4,
            decision=MemoryDecision.ASK,
        ),
    ]

    for candidate in candidates:
        decision, reason = policy.evaluate(candidate)

        print(f"\nMemory: {candidate.content}")
        print(f"Decision: {decision.value}")
        print(f"Reason: {reason}")


if __name__ == "__main__":
    main()
