from langchain_ollama import ChatOllama

from app.core.config import Settings


class OllamaProvider:
    def __init__(self, settings: Settings):
        self.base_url = settings.ollama_base_url

    async def generate(self, prompt: str, *, model: str, temperature: float) -> str:

        llm = ChatOllama(base_url=self.base_url, model=model, temperature=temperature)

        response = await llm.ainvoke(prompt)

        content = response.content

        if not isinstance(content, str):
            raise ValueError("Expected a text response from Ollama")

        return content
