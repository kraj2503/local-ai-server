from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_QUERY_KEYS = {
    "fbclid", "gclid", "dclid", "msclkid", "ref", "referrer",
    "source", "campaign", "trk", "trackingid", "lipi", "midtoken",
}


def canonicalize_url(url: str) -> str:
    """Normalize a job URL without dropping potentially meaningful job IDs."""
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only absolute HTTP/HTTPS job URLs are allowed.")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing credentials are not allowed.")
    host = parsed.hostname.lower()
    if host.startswith("www."):
        host = host[4:]
    port = parsed.port
    netloc = host if port is None or (parsed.scheme == "https" and port == 443) or (parsed.scheme == "http" and port == 80) else f"{host}:{port}"
    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered.startswith("utm_") or lowered in TRACKING_QUERY_KEYS:
            continue
        query.append((key, value))
    query.sort(key=lambda item: (item[0].lower(), item[1]))
    return urlunsplit((parsed.scheme.lower(), netloc, path, urlencode(query), ""))


def normalize_text(value: str | None) -> str:
    value = (value or "").casefold()
    value = re.sub(r"[^a-z0-9+#.]+", " ", value)
    return " ".join(value.split())


def make_identity_key(
    *, canonical_url: str, title: str, company: str | None,
    location: str | None, requisition_id: str | None = None,
) -> str:
    """Create a stable duplicate key across job boards when employer is known."""
    if company and title:
        identity = "|".join(
            [
                normalize_text(company),
                normalize_text(title),
                normalize_text(location),
                normalize_text(requisition_id),
            ]
        )
    else:
        identity = canonical_url
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
