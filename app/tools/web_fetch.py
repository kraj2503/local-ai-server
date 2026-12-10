import asyncio
import ipaddress
import json
import socket
import ssl
from io import BytesIO
from urllib.parse import urljoin, urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver
from bs4 import BeautifulSoup

from app.job_assistant.job_board_parsers import (
    analyze_job_board_page,
    format_job_board_detail_text,
)
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from pypdf import PdfReader

MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARS = 8_000
MAX_PDF_PAGES = 20
MAX_REDIRECTS = 5


class WebFetchInput(BaseModel):
    url: str = Field(
        description="The HTTP or HTTPS URL of the webpage or PDF to retrieve.",
        min_length=8,
        max_length=2000,
    )


async def validate_public_url(url: str) -> str:
    """Validate URL syntax and reject private IP literals."""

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
        expected_port = 443 if parsed.scheme == "https" else 80

        if port is not None and port != expected_port:
            raise ValueError("Only standard HTTP/HTTPS ports are supported.")

        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            # DNS names are checked by PublicOnlyResolver
            # during the actual connection.
            pass
        else:
            if not address.is_global:
                raise ValueError(
                    "Private or non-public network destinations are blocked."
                )

        return url

    except (ValueError, OSError) as exc:
        raise ValueError(f"URL validation failed: {exc}") from exc


class PublicOnlyResolver(AbstractResolver):
    """Resolve hostnames while rejecting all non-public IP addresses."""

    async def resolve(
        self,
        host: str,
        port: int = 0,
        family: socket.AddressFamily = socket.AF_INET,
    ):
        loop = asyncio.get_running_loop()

        records = await loop.getaddrinfo(
            host,
            port,
            family=family,
            type=socket.SOCK_STREAM,
        )

        results = []

        for record_family, _, proto, _, sockaddr in records:
            address = ipaddress.ip_address(sockaddr[0].split("%", 1)[0])

            if not address.is_global:
                raise ValueError(
                    "Private or non-public network destinations are blocked."
                )

            results.append(
                {
                    "hostname": host,
                    "host": str(address),
                    "port": port,
                    "family": record_family,
                    "proto": proto,
                    "flags": 0,
                }
            )

        if not results:
            raise OSError(f"No DNS addresses found for {host}.")

        return results

    async def close(self) -> None:
        pass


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
    resolver: AbstractResolver | None = None,
):
    """Build a tool for retrieving public HTML and PDF sources."""

    async def web_fetch(url: str) -> str:
        try:
            current_url = url
            content = None
            content_type = ""

            connector = aiohttp.TCPConnector(
                resolver=resolver or PublicOnlyResolver(),
                use_dns_cache=False,
                limit=5,
            )

            timeout = aiohttp.ClientTimeout(
                total=20,
                connect=10,
                sock_read=15,
            )

            async with aiohttp.ClientSession(
                connector=connector,
                timeout=timeout,
                trust_env=False,
            ) as client:

                for redirect_count in range(MAX_REDIRECTS + 1):
                    await validate_public_url(current_url)

                    async with client.get(
                        current_url,
                        headers={
                            "User-Agent": "HomeAIResearch/1.0",
                            "Accept": ("text/html,application/pdf;q=0.9,*/*;q=0.1"),
                        },
                        allow_redirects=False,
                    ) as response:

                        if response.status in (301, 302, 303, 307, 308):
                            if redirect_count == MAX_REDIRECTS:
                                return "Web fetch failed: Too many redirects."

                            location = response.headers.get("Location")

                            if not location:
                                return (
                                    "Web fetch failed: " "Redirect without a location."
                                )

                            current_url = urljoin(current_url, location)
                            continue

                        response.raise_for_status()

                        content_type = response.content_type.lower()

                        if content_type not in (
                            "text/html",
                            "application/xhtml+xml",
                            "application/pdf",
                        ):
                            return (
                                "Web fetch failed: Unsupported content type "
                                f"({content_type or 'unknown'})."
                            )

                        content_length = response.headers.get("Content-Length")

                        if content_length:
                            try:
                                declared_size = int(content_length)
                            except ValueError:
                                return "Web fetch failed: Invalid Content-Length."

                            if declared_size > MAX_DOWNLOAD_BYTES:
                                return (
                                    "Web fetch failed: "
                                    "Document exceeds the 10 MB limit."
                                )

                        chunks = []
                        total_bytes = 0

                        async for chunk in response.content.iter_chunked(65536):
                            total_bytes += len(chunk)

                            if total_bytes > MAX_DOWNLOAD_BYTES:
                                return (
                                    "Web fetch failed: "
                                    "Document exceeds the 10 MB limit."
                                )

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
            board_metadata = analyze_job_board_page(content, current_url)
            if board_metadata:
                title = str(board_metadata.get("title") or title)[:500]
                structured_text = format_job_board_detail_text(board_metadata)
                if structured_text:
                    text = f"{structured_text}\n\n{text}"
                public_metadata = {
                    key: value for key, value in board_metadata.items()
                    if not key.startswith("_")
                }
                metadata_line = "Job board metadata: " + json.dumps(
                    public_metadata, ensure_ascii=False, separators=(",", ":")
                )
            else:
                metadata_line = None

            header = [
                f"Source URL: {current_url}",
                "Content type: HTML",
                f"Title: {title}",
            ]
            if metadata_line:
                header.append(metadata_line)
            return "\n".join(header) + "\n\n" + (
                text or "No readable page text found."
            )

        except asyncio.TimeoutError:
            return "Web fetch failed: CONNECTION_TIMEOUT."

        except (aiohttp.ClientConnectorCertificateError, aiohttp.ClientConnectorSSLError, ssl.SSLError) as exc:
            return f"Web fetch failed: TLS_CERTIFICATE_ERROR ({type(exc).__name__})."

        except socket.gaierror as exc:
            return f"Web fetch failed: DNS_ERROR ({type(exc).__name__})."

        except aiohttp.ServerTimeoutError:
            return "Web fetch failed: CONNECTION_TIMEOUT."

        except aiohttp.ClientResponseError as exc:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            suffix = f" Retry-After: {retry_after}." if retry_after else ""
            return f"Web fetch failed: HTTP {exc.status} URL: {current_url}.{suffix}"

        except aiohttp.ClientConnectorError as exc:
            os_error = getattr(exc, "os_error", None)
            if isinstance(os_error, socket.gaierror):
                return f"Web fetch failed: DNS_ERROR ({type(os_error).__name__})."
            return f"Web fetch failed: CONNECTION_ERROR ({type(exc).__name__})."

        except aiohttp.ClientError as exc:
            return f"Web fetch failed: NETWORK_ERROR ({type(exc).__name__})."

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
