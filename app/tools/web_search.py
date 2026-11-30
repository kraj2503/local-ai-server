import json
from typing import Literal
from urllib.parse import urlsplit

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field


class WebSearchInput(BaseModel):
    query: str = Field(
        description="The topic or question to search for.",
        min_length=2,
        max_length=500,
    )
    categories: str | None = Field(
        default=None,
        description="Optional SearXNG categories, such as general or news.",
    )
    time_range: Literal["day", "week", "month", "year"] | None = Field(
        default=None,
        description="Optional publication time filter.",
    )
    max_results: int = Field(
        default=5,
        ge=1,
        le=10,
        description="Maximum number of search results.",
    )


def build_web_search_tool(base_url: str):
    """Build a web search tool backed by a configured SearXNG instance."""

    parsed = urlsplit(base_url)

    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Invalid SearXNG base URL.")

    endpoint = f"{base_url.rstrip('/')}/search"

    async def web_search(
        query: str,
        categories: str | None = None,
        time_range: str | None = None,
        max_results: int = 5,
    ) -> str:
        params = {
            "q": query,
            "format": "json",
        }

        if categories:
            params["categories"] = categories

        if time_range:
            params["time_range"] = time_range

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(endpoint, params=params)
                response.raise_for_status()
                data = response.json()

        except httpx.TimeoutException:
            return "Web search failed: SearXNG request timed out."

        except httpx.HTTPStatusError as exc:
            return (
                "Web search failed: SearXNG returned "
                f"HTTP {exc.response.status_code}."
            )

        except httpx.HTTPError as exc:
            return f"Web search failed: {type(exc).__name__}."

        except ValueError:
            return "Web search failed: SearXNG returned invalid JSON."

        results = []

        for item in data.get("results", [])[:max_results]:
            url = item.get("url", "")

            if not isinstance(url, str):
                continue

            parsed_url = urlsplit(url)

            if parsed_url.scheme not in ("http", "https") or not parsed_url.hostname:
                continue

            results.append(
                {
                    "title": str(item.get("title", ""))[:300],
                    "url": url[:2000],
                    "snippet": str(item.get("content", ""))[:1200],
                    "engines": item.get("engines", []),
                    "published_date": item.get("publishedDate"),
                }
            )

        return json.dumps(
            {
                "query": query,
                "number_of_results": data.get("number_of_results", 0),
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        )

    return StructuredTool.from_function(
        name="web_search",
        description=(
            "Search the internet using SearXNG. Use this for current information, "
            "research, recent developments, technical documentation, news, "
            "comparisons, and questions requiring external sources. "
            "You may perform multiple searches with different queries. "
            "Use the returned titles, snippets, URLs, and publication dates "
            "to synthesize an answer with source links."
        ),
        coroutine=web_search,
        args_schema=WebSearchInput,
    )
