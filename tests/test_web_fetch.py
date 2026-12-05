import asyncio
import socket
from io import BytesIO

import aiohttp
from aiohttp import web
from aiohttp.abc import AbstractResolver
import pytest
from pypdf import PdfWriter

from app.tools.web_fetch import (
    MAX_DOWNLOAD_BYTES,
    MAX_PDF_PAGES,
    PublicOnlyResolver,
    build_web_fetch_tool,
)


class LocalTestResolver(AbstractResolver):
    """Route test hostnames to a local test server."""

    def __init__(self, server_port):
        self.server_port = server_port

    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [
            {
                "hostname": host,
                "host": "127.0.0.1",
                "port": self.server_port,
                "family": socket.AF_INET,
                "proto": socket.IPPROTO_TCP,
                "flags": 0,
            }
        ]

    async def close(self):
        pass


def make_pdf(page_count=1):
    writer = PdfWriter()

    for _ in range(page_count):
        writer.add_blank_page(width=612, height=792)

    writer.add_metadata({"/Title": "Test PDF Documentation"})

    buffer = BytesIO()
    writer.write(buffer)

    return buffer.getvalue()


async def run_local_tool(handler, path="/"):
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)

    runner = web.AppRunner(app)
    await runner.setup()

    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()

    server_port = site._server.sockets[0].getsockname()[1]

    try:
        tool = build_web_fetch_tool(resolver=LocalTestResolver(server_port))

        return await tool.ainvoke({"url": f"http://example.test{path}"})
    finally:
        await runner.cleanup()


def run_tool(handler, path="/"):
    return asyncio.run(run_local_tool(handler, path))


def test_extract_html():
    async def handler(request):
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
        return web.Response(text=html, content_type="text/html")

    result = run_tool(handler, "/docs")

    assert "Documentation Test" in result
    assert "Official Documentation" in result
    assert "Important technical information" in result
    assert "Ignore this script" not in result
    assert "Navigation content" not in result
    assert "http://example.test/docs" in result


def test_extract_pdf():
    pdf = make_pdf()

    async def handler(request):
        return web.Response(
            body=pdf,
            content_type="application/pdf",
        )

    result = run_tool(handler, "/documentation.pdf")

    assert "Test PDF Documentation" in result
    assert "Content type: PDF" in result
    assert "Total pages: 1" in result
    assert "Pages extracted: 1" in result


def test_pdf_page_limit():
    pdf = make_pdf(MAX_PDF_PAGES + 1)

    async def handler(request):
        return web.Response(
            body=pdf,
            content_type="application/pdf",
        )

    result = run_tool(handler, "/large.pdf")

    assert f"Total pages: {MAX_PDF_PAGES + 1}" in result
    assert f"Pages extracted: {MAX_PDF_PAGES}" in result


def test_rejects_oversized_content_length():
    async def handler(request):
        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/html",
                "Content-Length": str(MAX_DOWNLOAD_BYTES + 1),
            },
        )
        await response.prepare(request)
        await response.write(b"small body")
        return response

    result = run_tool(handler, "/large")

    assert "exceeds the 10 MB limit" in result


def test_rejects_oversized_streamed_body():
    async def handler(request):
        response = web.StreamResponse(
            status=200,
            headers={"Content-Type": "text/html"},
        )
        response.enable_chunked_encoding()
        await response.prepare(request)

        chunk = b"x" * 65536
        remaining = MAX_DOWNLOAD_BYTES + 1

        while remaining > 0:
            size = min(remaining, len(chunk))
            await response.write(chunk[:size])
            remaining -= size

        return response

    result = run_tool(handler, "/stream")

    assert "exceeds the 10 MB limit" in result


def test_rejects_unsupported_content_type():
    async def handler(request):
        return web.Response(
            text="not a webpage or PDF",
            content_type="application/json",
        )

    result = run_tool(handler, "/data")

    assert "Unsupported content type" in result


def test_handles_http_error():
    async def handler(request):
        raise web.HTTPNotFound()

    result = run_tool(handler, "/missing")

    assert "HTTP 404" in result


def test_handles_rate_limit_and_preserves_retry_after():
    async def handler(request):
        raise web.HTTPTooManyRequests(headers={"Retry-After": "120"})

    result = run_tool(handler, "/rate-limited")
    assert "HTTP 429" in result
    assert "Retry-After: 120" in result


def test_redirect_to_localhost_is_blocked():
    requested_paths = []

    async def handler(request):
        requested_paths.append(request.path)

        raise web.HTTPFound("http://127.0.0.1/admin")

    result = run_tool(handler, "/redirect")

    assert "Web fetch failed" in result
    assert "Private or non-public network destinations are blocked" in result
    assert requested_paths == ["/redirect"]


def test_rejects_localhost_ip():
    tool = build_web_fetch_tool()

    result = asyncio.run(tool.ainvoke({"url": "http://127.0.0.1/"}))

    assert "Private or non-public network destinations are blocked" in result


def test_rejects_private_dns_resolution(monkeypatch):
    async def fake_getaddrinfo(
        self,
        host,
        port,
        family=0,
        type=0,
        proto=0,
        flags=0,
    ):
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("192.168.1.10", port),
            )
        ]

    monkeypatch.setattr(
        asyncio.BaseEventLoop,
        "getaddrinfo",
        fake_getaddrinfo,
    )

    async def check():
        resolver = PublicOnlyResolver()

        with pytest.raises(ValueError, match="Private"):
            await resolver.resolve("internal.example", 80)

    asyncio.run(check())


def test_rejects_mixed_public_and_private_dns(monkeypatch):
    async def fake_getaddrinfo(
        self,
        host,
        port,
        family=0,
        type=0,
        proto=0,
        flags=0,
    ):
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("93.184.216.34", port),
            ),
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("192.168.1.10", port),
            ),
        ]

    monkeypatch.setattr(
        asyncio.BaseEventLoop,
        "getaddrinfo",
        fake_getaddrinfo,
    )

    async def check():
        resolver = PublicOnlyResolver()

        with pytest.raises(ValueError, match="Private"):
            await resolver.resolve("mixed.example", 80)

    asyncio.run(check())
