"""Preview or remove trivial greeting memories.

Preview:
    .venv/bin/python scripts/cleanup_trivial_memories.py

Apply:
    .venv/bin/python scripts/cleanup_trivial_memories.py --apply

Conversation history is never deleted.
"""

import argparse
import asyncio

from sqlalchemy import select

from app.db.models.memory import Memory
from app.db.models.memory_approval import MemoryApproval
from app.db.session import get_session_factory
from app.memory.policy import is_trivial_conversation


async def cleanup(*, apply: bool) -> None:
    session_factory = get_session_factory()

    async with session_factory() as session:
        memories = list((await session.scalars(select(Memory))).all())

        pending_approvals = list(
            (
                await session.scalars(
                    select(MemoryApproval).where(MemoryApproval.status == "pending")
                )
            ).all()
        )

        matching_memories = [
            item for item in memories if is_trivial_conversation(item.content)
        ]

        matching_approvals = [
            item for item in pending_approvals if is_trivial_conversation(item.content)
        ]

        print("Trivial long-term memories:")

        for item in matching_memories:
            print(
                f"  [{item.id}] "
                f"(category={item.category}, active={item.is_active}) "
                f"{item.content}"
            )

        print("\nTrivial pending memory approvals:")

        for item in matching_approvals:
            print(f"  [{item.id}] {item.content}")

        print(
            f"\nFound {len(matching_memories)} memories and "
            f"{len(matching_approvals)} pending approvals."
        )

        if not apply:
            print("Preview only. Re-run with --apply " "to delete these entries.")
            return

        for item in matching_memories + matching_approvals:
            await session.delete(item)

        await session.commit()

        print("Cleanup committed. Conversation history was not changed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually delete matching memory rows.",
    )

    args = parser.parse_args()

    asyncio.run(cleanup(apply=args.apply))
