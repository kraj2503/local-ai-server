from langchain_ollama import OllamaEmbeddings

from app.core.config import Settings


class EmbeddingService:
    def __init__(self, settings: Settings):
        self.model = settings.embedding_model
        self.dimensions = settings.embedding_dimensions

        self.embeddings = OllamaEmbeddings(
            model=self.model,
            base_url=settings.ollama_base_url,
        )

    async def embed_text(self, text: str) -> list[float]:
        if not text.strip():
            raise ValueError("Cannot generate an embedding for empty text.")

        vector = await self.embeddings.aembed_query(text)

        if len(vector) != self.dimensions:
            raise ValueError(
                f"Expected {self.dimensions} dimensions, " f"received {len(vector)}."
            )

        return vector
