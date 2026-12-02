"""Conservative public-website research.

Only websites explicitly linked as the official website by Nominatim or Wikidata
are visited. robots.txt is obeyed, every page is same-site, links to documents or
binary downloads are not followed, and only clearly stated facts are extracted.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

from core.config import Settings
from core.errors import SourceUnavailableError
from core.text import clean_text, extract_documented_facts
from sources.http import SafeHttpClient

logger = logging.getLogger(__name__)

_NAV_WORDS = ("about", "history", "architecture", "campus", "facilities", "heritage", "buildings")


@dataclass
class WebPageFacts:
    url: str
    title: str
    facts: list[dict[str, Any]] = field(default_factory=list)
    description: str | None = None
    about_links: list[str] = field(default_factory=list)


@dataclass
class WebResearchResult:
    pages: list[WebPageFacts] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.meta_description: str | None = None
        self._in_title = False
        self._skip_depth = 0
        self._current_href: str | None = None
        self._current_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attributes = {key.lower(): value or "" for key, value in attrs}
        if tag == "title":
            self._in_title = True
        elif tag in {"script", "style", "noscript", "svg", "template"}:
            self._skip_depth += 1
        elif tag == "meta" and attributes.get("name", "").lower() == "description":
            self.meta_description = attributes.get("content") or None
        elif tag == "a" and attributes.get("href"):
            self._current_href = attributes["href"]
            self._current_text = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        elif tag in {"script", "style", "noscript", "svg", "template"} and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "a" and self._current_href:
            text = re.sub(r"\s+", " ", "".join(self._current_text)).strip()
            self.links.append((self._current_href, text))
            self._current_href = None
            self._current_text = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if self._skip_depth:
            return
        text = re.sub(r"\s+", " ", data).strip()
        if text:
            self.text_parts.append(text)
            if self._current_href is not None:
                self._current_text.append(text)


class OfficialWebsiteResearcher:
    def __init__(self, settings: Settings, http: SafeHttpClient) -> None:
        self.settings = settings
        self.http = http

    async def research(
        self,
        website_url: str,
        location_name: str,
        *,
        max_pages: int | None = None,
    ) -> WebResearchResult:
        result = WebResearchResult()
        if not website_url.startswith(("http://", "https://")):
            result.warnings.append("Official website URL was not http(s); skipped.")
            return result
        pages_limit = max_pages or self.settings.max_research_pages
        base_url = _normalise_page_url(website_url)
        if base_url is None:
            result.warnings.append("Official website URL was invalid; skipped.")
            return result
        queue: list[str] = [base_url]
        seen: set[str] = set()
        name_tokens = _significant_tokens(location_name)
        while queue and len(result.pages) < pages_limit:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            try:
                page = await self._fetch_page(url, name_tokens)
            except SourceUnavailableError as exc:
                result.warnings.append(str(exc.message))
                continue
            if page is None:
                continue
            result.pages.append(page)
            if len(result.pages) == 1:
                for href in page.about_links:
                    if href not in seen:
                        queue.append(href)
        if not result.pages:
            result.warnings.append("No official website pages could be retrieved.")
        return result

    async def _fetch_page(self, url: str, name_tokens: set[str]) -> WebPageFacts | None:
        response = await self.http.get_text(url, respect_robots=True, max_bytes=3 * 1024 * 1024)
        content_type = response.headers.get("content-type", "")
        if "html" not in content_type.lower():
            return None
        parser = _PageParser()
        try:
            parser.feed(response.text[:600_000])
        except Exception:
            return None
        text = clean_text(" ".join(parser.text_parts))[:200_000]
        if not text:
            return None
        tokens = _significant_tokens(text)
        # The page must mention the location; otherwise facts are likely unrelated.
        if name_tokens and not (name_tokens & tokens):
            return None
        title = clean_text(" ".join(parser.title_parts))[:300] or url
        facts = extract_documented_facts(text)
        return WebPageFacts(
            url=url,
            title=title,
            facts=facts,
            description=(
                clean_text(parser.meta_description)[:500] if parser.meta_description else None
            ),
            about_links=select_about_links(response.text, url),
        )


class _LinkCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href:
            self.links.append((self._href, " ".join(self._text)))
            self._href = None

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)


def _normalise_page_url(url: str) -> str | None:
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    path = parts.path or "/"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _significant_tokens(value: str) -> set[str]:
    stop = {
        "the",
        "and",
        "for",
        "with",
        "from",
        "this",
        "that",
        "our",
        "your",
        "about",
        "home",
        "page",
        "site",
        "www",
        "http",
        "https",
        "com",
    }
    return {token for token in re.findall(r"[a-zA-Z]{3,}", value.lower()) if token not in stop}


def select_about_links(html: str, base_url: str) -> list[str]:
    """Extract up to two same-site navigation links whose text suggests history."""
    collector = _LinkCollector()
    try:
        collector.feed(html[:400_000])
    except Exception:
        return []
    base_host = urlsplit(base_url).netloc.lower().removeprefix("www.")
    output: list[str] = []
    for href, text in collector.links:
        lowered = f"{href} {text}".lower()
        if not any(word in lowered for word in _NAV_WORDS):
            continue
        candidate = urljoin(base_url, href)
        parts = urlsplit(candidate)
        if parts.scheme not in {"http", "https"}:
            continue
        if parts.netloc.lower().removeprefix("www.") != base_host:
            continue
        if parts.path.lower().endswith((".pdf", ".zip", ".jpg", ".png")):
            continue
        cleaned = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        if cleaned not in output:
            output.append(cleaned)
        if len(output) >= 2:
            break
    return output
