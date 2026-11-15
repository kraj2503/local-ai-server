import asyncio

from app.core.config import Settings
from app.memory.embeddings import EmbeddingService


async def main():
    settings = Settings()
    service = EmbeddingService(settings)

    vector = await service.embed_text("My home server runs on a Dell G5 laptop.")

    print("Embedding dimensions:", len(vector))
    print("First five values:", vector[:5])


if __name__ == "__main__":
    asyncio.run(main())
