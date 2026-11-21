import asyncio

from app.core.config import get_settings
from app.memory.extractor import MemoryExtractor


async def main():
    settings = get_settings()
    extractor = MemoryExtractor(settings)

    conversation = [
        {
            "role": "user",
            "content": (
                "My home server runs on a Dell G5 5505 "
                "with 16 GB RAM. I prefer Python for backend development."
            ),
        },
        {
            "role": "assistant",
            "content": "Understood. I'll keep that technical context in mind.",
        },
    ]

    result = await extractor.extract(conversation)

    print("\nExtracted memories:")

    for candidate in result.candidates:
        print("\nContent:", candidate.content)
        print("Category:", candidate.category)
        print("Importance:", candidate.importance)
        print("Decision:", candidate.decision)
        print("Reason:", candidate.reason)


if __name__ == "__main__":
    asyncio.run(main())
