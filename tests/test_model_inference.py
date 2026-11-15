import asyncio

from app.core.config import get_settings
from app.providers.ollama import OllamaProvider


async def main():
    settings = get_settings()
    provider = OllamaProvider(settings)

    models = [
        "qwen3.5:4b",
        "qwen2.5:3b",
        "llama3:8b",
    ]

    for model in models:
        reasoning = provider._get_reasoning(model)

        print(f"\n{'=' * 45}")
        print(f"Model: {model}")
        print(f"Reasoning: {reasoning}")

        try:
            response = await provider.generate(
                "What is 12 multiplied by 8? Answer briefly.",
                model=model,
                temperature=0,
            )
            print(f"Response: {response}")

        except Exception as exc:
            print(f"Generation failed: {type(exc).__name__}: {exc}")

    print("\n--- STREAMING TEST ---")

    async for chunk in provider.stream(
        "Explain what a home server is in two sentences.",
        model=model,
        temperature=0,
    ):
        print(f"[{chunk['type']}] {chunk['content']}", end="", flush=True)

    print()
    for model in models:
        reasoning = provider._get_reasoning(model)

        print(f"\n{'=' * 45}")
        print(f"Model: {model}")
        print(f"Reasoning: {reasoning}")

        try:
            response = await provider.generate(
                "What is 12 multiplied by 8? Answer briefly.",
                model=model,
                temperature=0,
            )
            print(f"Generation: {response}")

            print("\nStreaming:")

            async for chunk in provider.stream(
                "Explain what a home server is in two sentences.",
                model=model,
                temperature=0,
            ):
                print(
                    f"[{chunk['type']}] {chunk['content']}",
                    end="",
                    flush=True,
                )

            print("\n")

        except Exception as exc:
            print(f"Test failed: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
