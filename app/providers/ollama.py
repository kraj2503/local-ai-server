from langchain_ollama import ChatOllama
from typing import AsyncIterator
from app.core.config import Settings
from app.providers.exceptions import (LLMProviderError,LLMConnectionError,LLMGenerationError)



class OllamaProvider:
    def __init__(self, settings: Settings):
        self.base_url = settings.ollama_base_url

    def _get_model(self,model:str,temperature:float):
        return ChatOllama(base_url=self.base_url,model=model,temperature=temperature)

    async def generate(self, prompt: str, *, model: str, temperature: float) -> str:

        llm = self._get_model(model,temperature) 

        try:
            response = await llm.ainvoke(prompt)

            if not isinstance(response.content,str):
                raise LLMGenerationError(
                    "Expected a text response"
                )

            return response.content
        except LLMGenerationError:
            raise

        except Exception as exec:
            raise LLMGenerationError(
                "Ollama Generation failed"
            ) from exec


    async def stream(self, prompt: str, *, model: str, temperature: float) -> str:

        llm = self._get_model(model,temperature)
        
        try:
            async for chunk in llm.astream(prompt):
                if isinstance(chunk.content, str) and chunk.content:
                    yield chunk.content
        except Exception as exec:
            raise LLMGenerationError(
                "Ollama streaming failed"
            ) from exec