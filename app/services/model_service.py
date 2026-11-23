import logging

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)


class ModelDiscoveryError(Exception):
    """Raised when Ollama model discovery fails."""


class ModelService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.base_url = settings.ollama_base_url.rstrip("/")

    async def list_models(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(f"{self.base_url}/api/tags")
                response.raise_for_status()
                payload = response.json()

        except (httpx.HTTPError, ValueError) as exc:
            logger.exception("Failed to retrieve Ollama models.")
            raise ModelDiscoveryError("Could not retrieve models from Ollama.") from exc

        models = []

        for item in payload.get("models", []):
            name = item.get("name") or item.get("model")

            if not name:
                continue

            reasoning = self.settings.model_reasoning.get(
                name,
                self.settings.model_reasoning.get(
                    name.split(":")[0],
                    False,
                ),
            )

            models.append(
                {
                    "name": name,
                    "size": item.get("size"),
                    "modified_at": item.get("modified_at"),
                    "digest": item.get("digest"),
                    "supports_thinking": bool(reasoning),
                    "default_reasoning": reasoning if reasoning else False,
                    "is_embedding": (
                        name == self.settings.embedding_model or "embed" in name.lower()
                    ),
                }
            )

        models.sort(key=lambda model: model["name"].lower())

        return {
            "models": models,
            "default_model": self.settings.default_model,
            "default_temperature": (self.settings.default_temperature),
            "default_num_predict": self.settings.num_predict,
        }
