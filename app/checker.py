"""URL validation, SSRF protection, and the actual HTTP check.

Security note: we resolve the hostname and reject private/reserved addresses
before every request (including every redirect hop). This blocks the common
SSRF cases, but a determined DNS-rebinding attacker can still race the gap
between our resolution and httpx's own resolution (TOCTOU). Fully closing
that requires connecting to the validated IP with SNI/Host pinning, which is
out of scope for a single-user monitor; it is documented in the README.
"""
from __future__ import annotations

import asyncio
import html as html_lib
import ipaddress
import re
import socket
import ssl
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx

MAX_REDIRECTS = 5
REDIRECT_CODES = {301, 302, 303, 307, 308}
USER_AGENT = "LiveLinkMonitor/1.0 (+link status checker)"


class UrlValidationError(ValueError):
    pass


@dataclass
class CheckResult:
    working: bool
    http_status: int | None
    response_ms: int | None
    error: str | None
    final_url: str
    page_title: str | None = None  # <title> from an HTML response, if found


TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
MAX_TITLE_BODY_BYTES = 64 * 1024


async def _read_page_title(resp: httpx.Response) -> str | None:
    """Read at most 64 KB of an HTML body and extract its <title>.

    Only called for working (2xx/3xx) text/html responses, so error-page
    titles like "404 Not Found" never become a link's name. Any failure
    here is non-fatal: the check result itself already succeeded.
    """
    content_type = resp.headers.get("content-type", "").lower()
    if "text/html" not in content_type:
        return None
    try:
        chunks: list[bytes] = []
        total = 0
        async for chunk in resp.aiter_bytes():
            chunks.append(chunk)
            total += len(chunk)
            if total >= MAX_TITLE_BODY_BYTES:
                break
        text = b"".join(chunks)[:MAX_TITLE_BODY_BYTES].decode(
            resp.encoding or "utf-8", errors="replace")
    except Exception:
        return None
    match = TITLE_RE.search(text)
    if not match:
        return None
    title = " ".join(html_lib.unescape(match.group(1)).split())[:200].strip()
    return title or None


def validate_url_syntax(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise UrlValidationError("URL is required.")
    if len(url) > 2048:
        raise UrlValidationError("URL is too long (max 2048 characters).")
    if any(c.isspace() or ord(c) < 32 for c in url):
        raise UrlValidationError(
            "URL contains spaces. Copy the full link without spaces.")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UrlValidationError("Only http:// and https:// URLs are supported.")
    if not parsed.hostname:
        raise UrlValidationError("URL must include a hostname.")
    if parsed.username or parsed.password:
        raise UrlValidationError("URLs with embedded usernames/passwords are not allowed.")
    return url


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # NOTE: is_site_local exists only on IPv6Address — touching it on an
    # IPv4Address raises AttributeError, which 500'd adding ANY public
    # IPv4 link live (2026-12-28). Guard it by type. Every other flag
    # used here exists on both address classes (verified in tests).
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or (isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local)
        or not ip.is_global
    )


async def assert_public_url(url: str, allow_private: bool) -> None:
    """Raise UrlValidationError if the URL points at a non-public address."""
    validate_url_syntax(url)
    if allow_private:
        return
    parsed = urlparse(url)
    host = parsed.hostname or ""
    # Literal IP in the URL: check directly, no DNS needed. The try only
    # wraps ip_address() itself — UrlValidationError is a ValueError
    # subclass, so raising it inside the try would be swallowed here.
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None  # not a literal IP; resolve below
    if ip is not None:
        if _is_blocked_ip(ip):
            raise UrlValidationError(
                "Blocked: URL points to a private/local network address."
            )
        return
    if host.lower() in ("localhost",) or host.lower().endswith(".local"):
        raise UrlValidationError("Blocked: URL points to a private/local network address.")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        # Let the real request produce the DNS error message; validation of
        # unresolvable names is the checker's job, not a hard reject here.
        # (A name that does not resolve cannot reach an internal service.)
        return
    for info in infos:
        sockaddr = info[4]
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        if _is_blocked_ip(ip):
            raise UrlValidationError(
                "Blocked: URL resolves to a private/local network address."
            )


def _friendly_error(exc: Exception) -> str:
    if isinstance(exc, httpx.ConnectTimeout):
        return "Connection timed out"
    if isinstance(exc, httpx.ReadTimeout):
        return "Server took too long to respond (read timeout)"
    if isinstance(exc, httpx.TimeoutException):
        return "Request timed out"
    if isinstance(exc, httpx.ConnectError):
        msg = str(exc).lower()
        cause = exc.__cause__
        if isinstance(cause, ssl.SSLError) or "ssl" in msg or "certificate" in msg:
            return "SSL/TLS error (invalid or expired certificate)"
        if isinstance(cause, socket.gaierror) or "name or service not known" in msg or "nodename" in msg or "getaddrinfo" in msg:
            return "DNS lookup failed (domain not found)"
        if "connection refused" in msg or isinstance(cause, ConnectionRefusedError) \
                or isinstance(exc.__context__, ConnectionRefusedError):
            return "Connection refused"
        return "Could not connect to server"
    if isinstance(exc, httpx.RemoteProtocolError):
        return "Server closed the connection unexpectedly"
    if isinstance(exc, httpx.HTTPError):
        return f"Network error: {exc.__class__.__name__}"
    return f"Check failed: {exc.__class__.__name__}"


async def _single_attempt(url: str, connect_timeout: float, read_timeout: float,
                          allow_private: bool) -> CheckResult:
    """One attempt, manually following redirects and validating every hop."""
    started = time.perf_counter()
    current = url
    timeout = httpx.Timeout(connect=connect_timeout, read=read_timeout,
                            write=read_timeout, pool=connect_timeout)
    # trust_env=False: checks must be direct connections. Honouring HTTP_PROXY
    # env vars would route checks through a proxy and defeat the SSRF checks.
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False,
                                 headers={"User-Agent": USER_AGENT}) as client:
        for hop in range(MAX_REDIRECTS + 1):
            await assert_public_url(current, allow_private)
            # Stream so a huge download body is never pulled down; we only
            # need the status line. Close immediately after headers arrive.
            page_title = None
            async with client.stream("GET", current) as resp:
                status = resp.status_code
                location = resp.headers.get("location")
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                # For a working HTML page, peek at the <title> (capped read)
                # so an untitled link can name itself. Response time above
                # is measured at headers, before this optional body read.
                if 200 <= status <= 399 and not (status in REDIRECT_CODES and location):
                    page_title = await _read_page_title(resp)
            if status in REDIRECT_CODES and location:
                if hop == MAX_REDIRECTS:
                    return CheckResult(False, status, elapsed_ms,
                                       f"Too many redirects (more than {MAX_REDIRECTS})", current)
                current = urljoin(current, location)
                continue
            working = 200 <= status <= 399
            error = None if working else f"HTTP {status}"
            return CheckResult(working, status, elapsed_ms, error, current, page_title)
    return CheckResult(False, None, None, "Too many redirects", current)  # unreachable


async def check_url(url: str, connect_timeout: float = 5.0, read_timeout: float = 10.0,
                    allow_private: bool = False, retries: int = 2) -> CheckResult:
    """Check a URL. Retries only temporary network failures (not HTTP errors)."""
    validate_url_syntax(url)
    last_error: Exception | None = None
    started = time.perf_counter()
    for attempt in range(retries + 1):
        try:
            return await _single_attempt(url, connect_timeout, read_timeout, allow_private)
        except UrlValidationError:
            raise
        except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
            last_error = exc
            if attempt < retries:
                await asyncio.sleep(0.6 * (attempt + 1))
                continue
        except httpx.InvalidURL as exc:
            raise UrlValidationError(f"Invalid URL: {exc}")
        except httpx.HTTPError as exc:
            last_error = exc
            break
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return CheckResult(False, None, elapsed_ms, _friendly_error(last_error), url)
