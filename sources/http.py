"""Hardened async HTTP client used by every external-source adapter.

Features:
* blocks SSRF targets (loopback/private/link-local/reserved addresses)
* manual redirect handling with re-validation of each hop
* response-size and timeout caps
* exponential backoff with jitter for 429/5xx/network errors
* optional robots.txt enforcement for public web pages
* offline mode for tests and air-gapped deployments
"""

from __future__ import annotations

import asyncio
import ipaddress
import json as jsonlib
import random
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from core.config import Settings
from core.errors import OfflineModeError, SourceUnavailableError
from core.logging import redact_url
from core.rate_limit import AsyncRateLimiter

Resolver = Callable[[str], list[str]]
_REDIRECT_CODES = {301, 302, 303, 307, 308}


@dataclass
class HttpResponse:
    status_code: int
    url: str
    content: bytes
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def text(self) -> str:
        encoding = "utf-8"
        content_type = self.headers.get("content-type", "")
        if "charset=" in content_type:
            encoding = content_type.split("charset=")[-1].split(";")[0].strip() or "utf-8"
        try:
            return self.content.decode(encoding, errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        try:
            return jsonlib.loads(self.content)
        except (ValueError, UnicodeDecodeError) as exc:
            raise SourceUnavailableError(
                f"Source returned invalid JSON from {redact_url(self.url)}"
            ) from exc


@dataclass
class _RobotsEntry:
    parser: RobotFileParser
    expires_at: float


class SafeHttpClient:
    """Async HTTP client with explicit safety controls.

    The optional ``resolver`` parameter is for tests only. Production uses the
    system resolver and validates every address.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        resolver: Resolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._resolver = resolver or self._system_resolver
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._robots: dict[str, _RobotsEntry] = {}
        self._dns_cache: dict[str, tuple[float, list[str]]] = {}

    async def __aenter__(self) -> SafeHttpClient:
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.settings.http_timeout_s),
            headers={
                "User-Agent": self.settings.user_agent,
                "Accept-Encoding": "gzip, deflate",
            },
            follow_redirects=False,
            transport=self._transport,
            trust_env=False,
        )
        return self

    async def __aexit__(self, *args: object) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("SafeHttpClient must be used as an async context manager")
        return self._client

    @staticmethod
    def _system_resolver(host: str) -> list[str]:
        return list(
            {info[4][0] for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
        )

    async def _resolve(self, host: str) -> list[str]:
        now = time.monotonic()
        cached = self._dns_cache.get(host)
        if cached and cached[0] > now:
            return cached[1]
        addresses = await asyncio.to_thread(self._resolver, host)
        self._dns_cache[host] = (now + 300, addresses)
        return addresses

    async def _validate_url(self, url: str) -> None:
        if self.settings.offline:
            raise OfflineModeError("Outbound network access is disabled (GEOTWIN_OFFLINE=true).")
        try:
            parts = urlsplit(url)
        except ValueError as exc:
            raise SourceUnavailableError("Malformed URL.") from exc
        if parts.scheme not in {"http", "https"}:
            raise SourceUnavailableError("Only http(s) URLs are permitted.")
        if not parts.hostname:
            raise SourceUnavailableError("URL has no host.")
        if parts.username or parts.password:
            raise SourceUnavailableError("Credentials in URLs are not permitted.")
        if parts.port is not None and parts.port not in {80, 443}:
            raise SourceUnavailableError("Only ports 80 and 443 are permitted.")
        host = parts.hostname.strip().lower()
        if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
            raise SourceUnavailableError("Local hosts are not permitted.")
        try:
            addresses = [host] if _is_ip(host) else await self._resolve(host)
        except OSError as exc:
            raise SourceUnavailableError(f"Could not resolve host {host!r}.") from exc
        if not addresses:
            raise SourceUnavailableError(f"Host {host!r} resolved to no addresses.")
        for address in addresses:
            try:
                ip = ipaddress.ip_address(address)
            except ValueError:
                raise SourceUnavailableError("Resolved address is invalid.") from None
            if not ip.is_global:
                raise SourceUnavailableError(
                    "Outbound requests to private, loopback or reserved addresses are blocked."
                )

    async def _robots_allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        entry = self._robots.get(origin)
        now = time.monotonic()
        if entry and entry.expires_at > now:
            return entry.parser.can_fetch(self.settings.user_agent, url)
        robots_url = origin + "/robots.txt"
        allowed_all = True
        parser = RobotFileParser()
        try:
            response = await self._request_once("GET", robots_url, timeout=10.0, max_bytes=512_000)
            if response.status_code in {401, 403}:
                allowed_all = False
                parser.parse(["User-agent: *", "Disallow: /"])
            elif 200 <= response.status_code < 300:
                parser.parse(response.text.splitlines())
            elif 400 <= response.status_code < 500:
                parser.parse(["User-agent: *", "Allow: /"])
            else:
                allowed_all = False
                parser.parse(["User-agent: *", "Disallow: /"])
        except Exception:
            # Conservative: do not fetch a page whose robots policy is unknown.
            allowed_all = False
            parser.parse(["User-agent: *", "Disallow: /"])
        self._robots[origin] = _RobotsEntry(parser=parser, expires_at=now + 3600)
        if not allowed_all:
            return False
        return parser.can_fetch(self.settings.user_agent, url)

    async def _request_once(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
        data: bytes | str | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        max_bytes: int | None = None,
    ) -> HttpResponse:
        limit = max_bytes or self.settings.max_download_mb * 1024 * 1024
        request_headers = {"User-Agent": self.settings.user_agent}
        if headers:
            request_headers.update(headers)
        async with self.client.stream(
            method,
            url,
            params=params,
            json=json,
            content=data,
            headers=request_headers,
            timeout=timeout or self.settings.http_timeout_s,
        ) as response:
            declared = response.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > limit:
                raise SourceUnavailableError(
                    f"Response from {redact_url(url)} exceeds the {limit // 1024} KiB limit."
                )
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > limit:
                    raise SourceUnavailableError(
                        f"Response from {redact_url(url)} exceeded the size limit."
                    )
                chunks.append(chunk)
            return HttpResponse(
                status_code=response.status_code,
                url=str(response.url),
                content=b"".join(chunks),
                headers={key.lower(): value for key, value in response.headers.items()},
            )

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
        data: bytes | str | None = None,
        headers: dict[str, str] | None = None,
        limiter: AsyncRateLimiter | None = None,
        respect_robots: bool = False,
        max_bytes: int | None = None,
        retries: int = 2,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Perform a request with safety, retry and rate-limit controls."""
        await self._validate_url(url)
        if respect_robots and not await self._robots_allowed(url):
            raise SourceUnavailableError(
                f"robots.txt disallows fetching {redact_url(url)} with this user agent."
            )
        attempts = max(1, retries + 1)
        last_error: Exception | None = None
        current_url = url
        current_method = method
        current_params = params
        for attempt in range(attempts):
            if limiter is not None:
                await limiter.wait()
            try:
                response = await self._request_once(
                    current_method,
                    current_url,
                    params=current_params,
                    json=json,
                    data=data,
                    headers=headers,
                    timeout=timeout,
                    max_bytes=max_bytes,
                )
                if response.status_code in _REDIRECT_CODES:
                    location = response.headers.get("location")
                    if not location:
                        raise SourceUnavailableError("Redirect response lacks Location header.")
                    current_url = urljoin(current_url, location)
                    current_params = None
                    await self._validate_url(current_url)
                    if response.status_code == 303 or (
                        response.status_code in {301, 302} and current_method != "GET"
                    ):
                        current_method = "GET"
                        data = None
                    continue
                if (
                    response.status_code == 429 or 500 <= response.status_code < 600
                ) and attempt < attempts - 1:
                    retry_after = response.headers.get("retry-after")
                    delay = (
                        min(10.0, float(retry_after))
                        if (retry_after or "").isdigit()
                        else 0.5 * (2**attempt) + random.uniform(0, 0.25)
                    )
                    await asyncio.sleep(delay)
                    continue
                return response
            except SourceUnavailableError:
                raise
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                last_error = exc
                if attempt < attempts - 1:
                    await asyncio.sleep(0.5 * (2**attempt) + random.uniform(0, 0.25))
                    continue
                raise SourceUnavailableError(
                    f"Network error while fetching {redact_url(current_url)}."
                ) from exc
            except httpx.HTTPError as exc:
                raise SourceUnavailableError(
                    f"HTTP error while fetching {redact_url(current_url)}."
                ) from exc
        raise SourceUnavailableError(
            f"Source unavailable after retries: {redact_url(current_url)}"
        ) from last_error

    async def get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        limiter: AsyncRateLimiter | None = None,
        max_bytes: int | None = None,
        retries: int = 2,
    ) -> Any:
        response = await self.request(
            "GET",
            url,
            params=params,
            headers=headers,
            limiter=limiter,
            max_bytes=max_bytes,
            retries=retries,
        )
        if response.status_code >= 400:
            raise SourceUnavailableError(
                f"Source returned HTTP {response.status_code} from {redact_url(url)}."
            )
        return response.json()

    async def get_text(
        self,
        url: str,
        *,
        respect_robots: bool = True,
        max_bytes: int | None = None,
        retries: int = 1,
    ) -> HttpResponse:
        response = await self.request(
            "GET",
            url,
            respect_robots=respect_robots,
            max_bytes=max_bytes,
            retries=retries,
        )
        if response.status_code >= 400:
            raise SourceUnavailableError(
                f"Page returned HTTP {response.status_code} from {redact_url(url)}."
            )
        return response


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False
