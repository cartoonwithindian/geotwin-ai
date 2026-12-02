"""Auth, path-safety and SSRF protections."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from core.config import Settings
from core.errors import (
    ConfigurationError,
    OfflineModeError,
    SourceUnavailableError,
    UnauthorizedError,
)
from core.security import (
    ensure_within,
    extract_api_key,
    sanitize_filename,
    verify_api_key,
)
from sources.http import SafeHttpClient


def test_extract_api_key_prefers_header_and_parses_bearer():
    assert extract_api_key("Bearer secret", "header-key") == "header-key"
    assert extract_api_key("Bearer secret", None) == "secret"
    assert extract_api_key("Basic abc", None) is None
    assert extract_api_key(None, None) is None


def test_verify_api_key_allows_insecure_dev_only_when_opted_in(settings):
    verify_api_key(None, settings)

    strict = settings.model_copy(update={"allow_insecure_dev": False, "api_key": None})
    with pytest.raises(ConfigurationError):
        verify_api_key(None, strict)

    keyed = settings.model_copy(
        update={"allow_insecure_dev": False, "api_key": SecretStr("correct")}
    )
    verify_api_key("correct", keyed)
    with pytest.raises(UnauthorizedError):
        verify_api_key(None, keyed)
    with pytest.raises(UnauthorizedError):
        verify_api_key("wrong", keyed)


def test_filename_sanitisation_removes_directories_and_control_characters():
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("hello<>world.pdf") == "hello_world.pdf"
    assert sanitize_filename("   ") == "upload.pdf"


def test_ensure_within_blocks_path_traversal(tmp_path):
    base = tmp_path / "uploads"
    inside = base / "project" / "file.pdf"
    assert ensure_within(base, inside) == inside.resolve()
    with pytest.raises(UnauthorizedError):
        ensure_within(base, base.parent / "outside.pdf")


def _settings(settings: Settings, **overrides) -> Settings:
    return settings.model_copy(update=overrides)


@pytest.mark.asyncio
async def test_offline_mode_blocks_all_requests(settings):
    async with SafeHttpClient(settings) as http:
        with pytest.raises(OfflineModeError):
            await http.request("GET", "https://example.com/data")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://localhost/",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
        "http://example.com:8080/",
        "http://user:pass@example.com/",
    ],
)
async def test_ssrf_targets_are_blocked_before_network_access(settings, url):
    online = _settings(settings, offline=False)
    async with SafeHttpClient(online) as http:
        with pytest.raises(SourceUnavailableError):
            await http.request("GET", url)


@pytest.mark.asyncio
async def test_mocked_public_request_succeeds(settings):
    online = _settings(settings, offline=False)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "example.com"
        return httpx.Response(
            200,
            json={"ok": True},
            headers={"content-type": "application/json"},
        )

    transport = httpx.MockTransport(handler)
    async with SafeHttpClient(
        online, resolver=lambda host: ["93.184.216.34"], transport=transport
    ) as http:
        assert await http.get_json("https://example.com/ok") == {"ok": True}


@pytest.mark.asyncio
async def test_redirect_to_private_address_is_blocked(settings):
    online = _settings(settings, offline=False)
    contacted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        contacted.append(str(request.url))
        return httpx.Response(
            302,
            headers={"location": "http://127.0.0.1/internal"},
        )

    transport = httpx.MockTransport(handler)
    async with SafeHttpClient(
        online, resolver=lambda host: ["93.184.216.34"], transport=transport
    ) as http:
        with pytest.raises(SourceUnavailableError):
            await http.request("GET", "https://example.com/redirect", retries=0)
    assert contacted == ["https://example.com/redirect"]


@pytest.mark.asyncio
async def test_response_size_cap_is_enforced(settings):
    online = _settings(settings, offline=False)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 2048)

    transport = httpx.MockTransport(handler)
    async with SafeHttpClient(
        online, resolver=lambda host: ["93.184.216.34"], transport=transport
    ) as http:
        with pytest.raises(SourceUnavailableError):
            await http.request("GET", "https://example.com/big", max_bytes=100, retries=0)


def test_path_resolution_is_stable(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    nested = base / "a" / "b.txt"
    nested.parent.mkdir(parents=True)
    nested.write_text("x")
    assert ensure_within(base, nested) == nested.resolve()
    assert Path(ensure_within(base, nested)).is_file()
