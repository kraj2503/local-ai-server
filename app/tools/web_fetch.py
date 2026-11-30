import asyncio
import ipaddress
import socket
from io import BytesIO
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from pypdf import PdfReader

MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARS = 25_000
MAX_PDF_PAGES = 20
MAX_REDIRECTS = 5


class WebFetchInput(BaseModel):
    url: str = Field(
        description="The HTTP or HTTPS URL of the webpage or PDF to retrieve.",
        min_length=8,
        max_length=2000,
    )


async def validate_public_url(url: str) -> str:
    """Validate URL syntax and reject private or non-public destinations."""

    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname

        if (
            parsed.scheme not in ("http", "https")
            or not hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
        ):
            raise ValueError("Only public HTTP/HTTPS URLs are supported.")

        port = parsed.port
        if port is not None and port not in (80, 443):
            raise ValueError("Only standard HTTP/HTTPS ports are supported.")

        try:
            ip = ipaddress.ip_address(hostname)
            addresses = [ip]
        except ValueError:
            records = await asyncio.to_thread(
                socket.getaddrinfo,
                hostname,
                port or (443 if parsed.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
            addresses = [ipaddress.ip_address(record[4][0]) for record in records]

        if not addresses or any(not address.is_global for address in addresses):
            raise ValueError("Private or non-public network destinations are blocked.")

        return url

    except (ValueError, socket.gaierror) as exc:
        raise ValueError(f"URL validation failed: {exc}") from exc


def extract_html(content: bytes) -> tuple[str, str]:
    soup = BeautifulSoup(content, "html.parser")

    title = soup.title.get_text(" ", strip=True) if soup.title else ""

    for element in soup(
        ["script", "style", "noscript", "nav", "footer", "header", "svg"]
    ):
        element.decompose()

    main = soup.find("main") or soup.find("article") or soup.body or soup

    text = main.get_text(" ", strip=True)

    return title[:500], text[:MAX_TEXT_CHARS]


def extract_pdf(content: bytes) -> tuple[str, str, int]:
    reader = PdfReader(BytesIO(content), strict=False)

    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs are not supported.")

    total_pages = len(reader.pages)
    extracted_pages = []

    for page_number, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
        page_text = page.extract_text() or ""
        if page_text.strip():
            extracted_pages.append(f"[Page {page_number}]\n{page_text}")

    metadata = reader.metadata
    title = str(metadata.title or "") if metadata else ""

    text = "\n\n".join(extracted_pages)

    return title[:500], text[:MAX_TEXT_CHARS], total_pages


def build_web_fetch_tool(
    transport: httpx.AsyncBaseTransport | None = None,
):
    """Build a tool for retrieving and extracting public HTML and PDF sources."""

    async def web_fetch(url: str) -> str:
        try:
            current_url = url
            content = None
            content_type = ""

            async with httpx.AsyncClient(
                timeout=httpx.Timeout(20.0),
                follow_redirects=False,
                trust_env=False,
                transport=transport,
            ) as client:

                for redirect_count in range(MAX_REDIRECTS + 1):
                    await validate_public_url(current_url)

                    async with client.stream(
                        "GET",
                        current_url,
                        headers={
                            "User-Agent": "HomeAIResearch/1.0",
                            "Accept": "text/html,application/pdf;q=0.9,*/*;q=0.1",
                        },
                    ) as response:

                        if response.is_redirect:
                            if redirect_count == MAX_REDIRECTS:
                                return "Web fetch failed: Too many redirects."

                            location = response.headers.get("location")
                            if not location:
                                return "Web fetch failed: Redirect without a location."

                            current_url = urljoin(current_url, location)
                            continue

                        response.raise_for_status()

                        content_type = (
                            response.headers.get("content-type", "")
                            .split(";")[0]
                            .strip()
                            .lower()
                        )

                        if content_type not in (
                            "text/html",
                            "application/xhtml+xml",
                            "application/pdf",
                        ):
                            return (
                                "Web fetch failed: Unsupported content type "
                                f"({content_type or 'unknown'})."
                            )

                        content_length = response.headers.get("content-length")
                        if content_length and int(content_length) > MAX_DOWNLOAD_BYTES:
                            return "Web fetch failed: Document exceeds the 10 MB limit."

                        chunks = []
                        total_bytes = 0

                        async for chunk in response.aiter_bytes():
                            total_bytes += len(chunk)

                            if total_bytes > MAX_DOWNLOAD_BYTES:
                                return "Web fetch failed: Document exceeds the 10 MB limit."

                            chunks.append(chunk)

                        content = b"".join(chunks)
                        break

            if content is None:
                return "Web fetch failed: No document was retrieved."

            if content_type == "application/pdf":
                title, text, total_pages = extract_pdf(content)
                return (
                    f"Source URL: {current_url}\n"
                    f"Content type: PDF\n"
                    f"Title: {title}\n"
                    f"Total pages: {total_pages}\n"
                    f"Pages extracted: {min(total_pages, MAX_PDF_PAGES)}\n\n"
                    f"{text or 'No extractable text found. This may be a scanned PDF.'}"
                )

            title, text = extract_html(content)

            return (
                f"Source URL: {current_url}\n"
                f"Content type: HTML\n"
                f"Title: {title}\n\n"
                f"{text or 'No readable page text found.'}"
            )

        except httpx.TimeoutException:
            return "Web fetch failed: Request timed out."

        except httpx.HTTPStatusError as exc:
            return f"Web fetch failed: HTTP {exc.response.status_code}."

        except httpx.HTTPError as exc:
            return f"Web fetch failed: {type(exc).__name__}."

        except (ValueError, OSError) as exc:
            return f"Web fetch failed: {exc}"

        except Exception as exc:
            return f"Web fetch failed: {type(exc).__name__}."

    return StructuredTool.from_function(
        name="web_fetch",
        description=(
            "Retrieve and read a public HTML webpage or PDF document. "
            "Use this after web_search to inspect actual source material. "
            "Prefer official documentation and primary sources. "
            "Use the extracted content as evidence and retain the returned source URL."
        ),
        coroutine=web_fetch,
        args_schema=WebFetchInput,
    )
