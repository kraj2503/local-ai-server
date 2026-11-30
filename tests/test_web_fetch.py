import asyncio
from io import BytesIO
import socket

import httpx
import pytest
from pypdf import PdfWriter

from app.tools.web_fetch import (
    MAX_DOWNLOAD_BYTES,
    MAX_PDF_PAGES,
    build_web_fetch_tool,
    validate_public_url,
)


def run_tool(tool, url):
    return asyncio.run(tool.ainvoke({"url": url}))


@pytest.fixture
def allow_test_urls(monkeypatch):
    async def allow(url):
        return url

    monkeypatch.setattr(
        "app.tools.web_fetch.validate_public_url",
        allow,
    )


def make_pdf(page_count=1):
    writer = PdfWriter()

    for _ in range(page_count):
        writer.add_blank_page(width=612, height=792)

    writer.add_metadata({"/Title": "Test PDF Documentation"})

    buffer = BytesIO()
    writer.write(buffer)

    return buffer.getvalue()


def test_extract_html(allow_test_urls):
    html = """
    <html>
        <head><title>Documentation Test</title></head>
        <body>
            <nav>Navigation content</nav>
            <main>
                <h1>Official Documentation</h1>
                <p>Important technical information.</p>
                <script>Ignore this script</script>
            </main>
        </body>
    </html>
    """

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            text=html,
            headers={"Content-Type": "text/html"},
        )
    )

    result = run_tool(build_web_fetch_tool(transport), "https://example.com/docs")

    assert "Documentation Test" in result
    assert "Official Documentation" in result
    assert "Important technical information" in result
    assert "Ignore this script" not in result
    assert "Navigation content" not in result
    assert "https://example.com/docs" in result


def test_extract_pdf():
    pdf = make_pdf()

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            content=pdf,
            headers={"Content-Type": "application/pdf"},
        )
    )

    result = run_tool(
        build_web_fetch_tool(transport),
        "https://example.com/documentation.pdf",
    )

    assert "Test PDF Documentation" in result
    assert "Content type: PDF" in result
    assert "Total pages: 1" in result
    assert "Pages extracted: 1" in result


def test_pdf_page_limit():
    pdf = make_pdf(MAX_PDF_PAGES + 1)

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            content=pdf,
            headers={"Content-Type": "application/pdf"},
        )
    )

    result = run_tool(
        build_web_fetch_tool(transport),
        "https://example.com/large.pdf",
    )

    assert f"Total pages: {MAX_PDF_PAGES + 1}" in result
    assert f"Pages extracted: {MAX_PDF_PAGES}" in result


def test_rejects_oversized_content_length(allow_test_urls):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            content=b"small body",
            headers={
                "Content-Type": "text/html",
                "Content-Length": str(MAX_DOWNLOAD_BYTES + 1),
            },
        )
    )

    result = run_tool(
        build_web_fetch_tool(transport),
        "https://example.com/large",
    )

    assert "exceeds the 10 MB limit" in result


def test_rejects_unsupported_content_type(allow_test_urls):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            text="not a webpage or PDF",
            headers={"Content-Type": "application/json"},
        )
    )

    result = run_tool(
        build_web_fetch_tool(transport),
        "https://example.com/data",
    )

    assert "Unsupported content type" in result


def test_handles_http_error(allow_test_urls):
    transport = httpx.MockTransport(lambda request: httpx.Response(404))

    result = run_tool(
        build_web_fetch_tool(transport),
        "https://example.com/missing",
    )

    assert "HTTP 404" in result


def test_rejects_localhost_ip():
    with pytest.raises(ValueError):
        asyncio.run(validate_public_url("http://127.0.0.1/"))


def test_rejects_private_dns_resolution(monkeypatch):
    async def fake_to_thread(func, *args, **kwargs):
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("192.168.1.10", 80),
            )
        ]

    monkeypatch.setattr(
        "app.tools.web_fetch.asyncio.to_thread",
        fake_to_thread,
    )

    with pytest.raises(ValueError, match="Private"):
        asyncio.run(validate_public_url("http://internal.example/"))


def test_redirect_to_localhost_is_blocked(monkeypatch):
    async def fake_to_thread(func, *args, **kwargs):
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("93.184.216.34", 443),
            )
        ]

    monkeypatch.setattr(
        "app.tools.web_fetch.asyncio.to_thread",
        fake_to_thread,
    )

    requested_urls = []

    def handler(request):
        requested_urls.append(str(request.url))

        return httpx.Response(
            302,
            headers={"Location": "http://127.0.0.1/admin"},
        )

    transport = httpx.MockTransport(handler)

    result = run_tool(
        build_web_fetch_tool(transport),
        "https://example.com/redirect",
    )
    assert "Web fetch failed" in result
    assert "Private or non-public network destinations are blocked" in result
    assert len(requested_urls) == 1
    assert "127.0.0.1" not in requested_urls[0]
    assert "127.0.0.1" not in requested_urls[0]
