"""Wikipedia, Wikidata and Wikimedia Commons adapters.

Wikipedia/Wikidata data is secondary evidence: it is recorded as ``estimated``
unless corroborated or backed by an authorized document. Commons images are
downloaded only with their license/attribution metadata intact.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from core.config import Settings
from core.errors import SourceUnavailableError
from core.rate_limit import WIKIMEDIA_LIMITER
from core.text import clean_text, parse_floors, parse_height_m, parse_year
from sources.http import SafeHttpClient

logger = logging.getLogger(__name__)

_INFOBOX_NAMES = {
    "infobox building",
    "infobox university",
    "infobox college",
    "infobox school",
    "infobox historic site",
    "infobox monument",
    "infobox venue",
    "infobox convention center",
    "infobox hotel",
    "infobox hospital",
    "infobox library",
    "infobox museum",
}


@dataclass
class WikipediaFacts:
    title: str
    url: str
    page_id: int | None = None
    revision_id: int | None = None
    wikibase_item: str | None = None
    facts: dict[str, Any] = field(default_factory=dict)
    infobox: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass
class WikidataFacts:
    entity_id: str
    url: str
    label: str | None = None
    facts: dict[str, Any] = field(default_factory=dict)
    reference_urls: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class CommonsImage:
    title: str
    page_url: str
    image_url: str
    width: int
    height: int
    license: str | None
    attribution: str | None
    description: str | None
    mime: str | None


def _strip_refs(value: str) -> str:
    value = re.sub(r"<!--.*?-->", " ", value, flags=re.S)
    value = re.sub(r"<ref\b[^>]*/>", " ", value, flags=re.I)
    return re.sub(r"<ref\b[^>]*>.*?</ref>", " ", value, flags=re.I | re.S)


def _strip_wiki(value: str | None) -> str:
    if not value:
        return ""
    text = _strip_refs(value)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\[\[(?:[^|\]]+\|)?([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"\{\{convert\|([^}|]+)\|([^}|]+)(?:\|[^}]*)?\}\}", r"\1 \2", text, flags=re.I)
    text = re.sub(r"\{\{URL\|([^}|]+)(?:\|[^}]*)?\}\}", r"\1", text, flags=re.I)
    text = re.sub(r"\{\{nowrap\|([^}|]+)\}\}", r"\1", text, flags=re.I)
    text = re.sub(r"\{\{[^}]*\}\}", " ", text)
    text = text.replace("'''", "").replace("''", "")
    return re.sub(r"\s+", " ", text).strip(" ,;|")


def _find_infobox(wikitext: str) -> tuple[str, dict[str, str]] | None:
    for match in re.finditer(r"\{\{\s*(Infobox\s+[A-Za-z ]+)", wikitext, flags=re.I):
        raw_name = re.sub(r"\s+", " ", match.group(1)).strip().lower()
        if raw_name not in _INFOBOX_NAMES:
            continue
        start = match.start()
        depth = 0
        index = start
        while index < len(wikitext) - 1:
            pair = wikitext[index : index + 2]
            if pair == "{{":
                depth += 1
                index += 2
                continue
            if pair == "}}":
                depth -= 1
                index += 2
                if depth == 0:
                    body = wikitext[start + 2 : index - 2]
                    return raw_name, _parse_template_params(body)
                continue
            index += 1
    return None


def _parse_template_params(body: str) -> dict[str, str]:
    body = _strip_refs(body)
    # Drop the template name before the first top-level pipe.
    parts: list[str] = []
    buffer: list[str] = []
    curly = square = 0
    index = 0
    while index < len(body):
        pair = body[index : index + 2]
        if pair == "{{":
            curly += 1
            buffer.append(pair)
            index += 2
            continue
        if pair == "}}" and curly:
            curly -= 1
            buffer.append(pair)
            index += 2
            continue
        if pair == "[[":
            square += 1
            buffer.append(pair)
            index += 2
            continue
        if pair == "]]" and square:
            square -= 1
            buffer.append(pair)
            index += 2
            continue
        if body[index] == "|" and curly == 0 and square == 0:
            parts.append("".join(buffer))
            buffer = []
            index += 1
            continue
        buffer.append(body[index])
        index += 1
    parts.append("".join(buffer))

    params: dict[str, str] = {}
    values = parts[1:] if parts else []
    for part in values:
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        clean_key = key.strip().lower()
        if clean_key:
            params[clean_key] = value.strip()
    return params


class WikipediaClient:
    def __init__(self, settings: Settings, http: SafeHttpClient) -> None:
        self.settings = settings
        self.http = http

    async def _get_json(self, params: dict[str, Any]) -> dict[str, Any]:
        payload = await self.http.get_json(
            self.settings.wikipedia_api_url,
            params={"format": "json", "formatversion": 2, **params},
            limiter=WIKIMEDIA_LIMITER,
            max_bytes=8 * 1024 * 1024,
        )
        if not isinstance(payload, dict):
            raise SourceUnavailableError("Wikipedia returned an unexpected response.")
        return payload

    async def find_title(
        self,
        query: str,
        latitude: float,
        longitude: float,
        *,
        preferred_title: str | None = None,
        radius_m: int = 2000,
    ) -> str | None:
        """Find the most relevant Wikipedia article, preferring geosearch."""
        if preferred_title:
            if re.match(r"^[a-z]{2,3}:", preferred_title):
                return preferred_title.split(":", 1)[1]
            return preferred_title
        try:
            payload = await self._get_json(
                {
                    "action": "query",
                    "list": "geosearch",
                    "gscoord": f"{latitude}|{longitude}",
                    "gsradius": max(10, min(radius_m, 10_000)),
                    "gslimit": 10,
                    "gsnamespace": 0,
                }
            )
            pages = (payload.get("query") or {}).get("geosearch") or []
            if pages:
                tokens = _tokens(query)
                best = max(
                    pages,
                    key=lambda page: (
                        len(tokens & _tokens(str(page.get("title", "")))),
                        -float(page.get("dist") or 0),
                    ),
                )
                if tokens & _tokens(str(best.get("title", ""))) or len(pages) == 1:
                    return str(best.get("title"))
        except SourceUnavailableError as exc:
            logger.warning("Wikipedia geosearch failed: %s", exc.message)

        try:
            payload = await self._get_json(
                {
                    "action": "query",
                    "list": "search",
                    "srsearch": query,
                    "srlimit": 5,
                    "srnamespace": 0,
                }
            )
            results = (payload.get("query") or {}).get("search") or []
            tokens = _tokens(query)
            ranked = sorted(
                results,
                key=lambda item: len(tokens & _tokens(str(item.get("title", "")))),
                reverse=True,
            )
            if ranked and len(tokens & _tokens(str(ranked[0].get("title", "")))) > 0:
                return str(ranked[0].get("title"))
        except SourceUnavailableError as exc:
            logger.warning("Wikipedia search failed: %s", exc.message)
        return None

    async def get_page_facts(self, title: str) -> WikipediaFacts | None:
        """Fetch wikitext + pageprops and extract only explicitly stated facts."""
        payload = await self._get_json(
            {
                "action": "query",
                "prop": "revisions|pageprops|info",
                "rvprop": "content|ids",
                "rvslots": "main",
                "inprop": "url",
                "titles": title,
                "redirects": 1,
            }
        )
        pages = (payload.get("query") or {}).get("pages") or []
        if not pages:
            return None
        page = pages[0]
        if page.get("missing") or not page.get("revisions"):
            return None
        content = ((page["revisions"][0].get("slots") or {}).get("main") or {}).get("content") or ""
        full_url = page.get("fullurl") or (
            "https://en.wikipedia.org/wiki/"
            + quote(str(page.get("title", title)).replace(" ", "_"))
        )
        result = WikipediaFacts(
            title=str(page.get("title") or title),
            url=str(full_url),
            page_id=page.get("pageid"),
            revision_id=(page.get("revisions") or [{}])[0].get("revid"),
            wikibase_item=(page.get("pageprops") or {}).get("wikibase_item"),
        )
        infobox = _find_infobox(content)
        if not infobox:
            result.warnings.append("No recognised building/institution infobox found.")
            return result
        _, params = infobox
        result.infobox = {key: _strip_wiki(value) for key, value in params.items()}

        height_raw = params.get("height")
        height, note = parse_height_m(_strip_wiki(height_raw) if height_raw else None)
        if height is not None:
            result.facts["height_meters"] = height
        elif note:
            result.warnings.append(note)

        floors_raw = params.get("floor_count") or params.get("floors")
        floors, note = parse_floors(_strip_wiki(floors_raw))
        if floors is not None:
            result.facts["floors"] = floors
        elif note:
            result.warnings.append(note)

        architect = result.infobox.get("architect") or result.infobox.get("architects")
        if architect and len(architect) <= 120:
            result.facts["architect"] = architect

        year_raw = (
            params.get("opened")
            or params.get("completed")
            or params.get("built")
            or params.get("established")
        )
        year = parse_year(_strip_wiki(year_raw))
        if year is not None:
            result.facts["year_built"] = year

        style = result.infobox.get("architectural_style") or result.infobox.get("style")
        if style and len(style) <= 100:
            result.facts["architectural_style"] = style

        name_raw = result.infobox.get("name") or result.infobox.get("building_name")
        if name_raw and len(name_raw) <= 200:
            result.facts["official_name"] = name_raw

        website = result.infobox.get("website") or result.infobox.get("url")
        if website:
            if not website.startswith(("http://", "https://")):
                website = "https://" + website.lstrip("/")
            result.facts["website"] = website
        return result


class WikidataClient:
    def __init__(self, settings: Settings, http: SafeHttpClient) -> None:
        self.settings = settings
        self.http = http

    async def _get_entities(
        self, ids: list[str], props: str, languages: str = "en|mul"
    ) -> dict[str, Any]:
        payload = await self.http.get_json(
            self.settings.wikidata_api_url,
            params={
                "action": "wbgetentities",
                "ids": "|".join([qid for qid in ids if _valid_qid(qid)]),
                "props": props,
                "languages": languages,
                "format": "json",
            },
            limiter=WIKIMEDIA_LIMITER,
            max_bytes=8 * 1024 * 1024,
        )
        if not isinstance(payload, dict):
            raise SourceUnavailableError("Wikidata returned an unexpected response.")
        return payload

    async def get_facts(self, entity_id: str) -> WikidataFacts | None:
        if not _valid_qid(entity_id):
            return None
        payload = await self._get_entities([entity_id], "claims|labels|descriptions")
        entity = (payload.get("entities") or {}).get(entity_id)
        if not isinstance(entity, dict) or entity.get("missing"):
            return None
        labels = entity.get("labels") or {}
        label = (labels.get("en") or labels.get("mul") or {}).get("value")
        result = WikidataFacts(
            entity_id=entity_id,
            url=f"https://www.wikidata.org/wiki/{entity_id}",
            label=label,
        )
        claims = entity.get("claims") or {}
        _collect_reference_urls(claims, result.reference_urls)

        height = _first_quantity(claims, "P2048", result.warnings)
        if height is not None:
            amount, unit = height
            if unit == "Q11573":  # metre
                result.facts["height_meters"] = round(amount, 2)
            elif unit == "Q3710":  # foot
                result.facts["height_meters"] = round(amount * 0.3048, 2)
            else:
                result.warnings.append("Wikidata height uses an unsupported unit; ignored.")

        floors = _first_quantity(claims, "P1101", result.warnings)
        if floors is not None and float(floors[0]).is_integer() and 1 <= int(floors[0]) <= 300:
            result.facts["floors"] = int(floors[0])

        architect_ids = _entity_ids(claims, "P84")
        style_ids = _entity_ids(claims, "P149")
        label_ids = list(dict.fromkeys(architect_ids + style_ids))
        labels_by_id: dict[str, str] = {}
        if label_ids:
            label_payload = await self._get_entities(label_ids[:20], "labels")
            for qid, item in (label_payload.get("entities") or {}).items():
                item_labels = (item or {}).get("labels") or {}
                text = (item_labels.get("en") or item_labels.get("mul") or {}).get("value")
                if text:
                    labels_by_id[qid] = text
        if architect_ids:
            names = [labels_by_id.get(qid, qid) for qid in architect_ids]
            result.facts["architect"] = ", ".join(names)
            if not labels_by_id:
                result.warnings.append("Architect entity labels unavailable; QIDs retained.")
        if style_ids:
            names = [labels_by_id.get(qid) for qid in style_ids if labels_by_id.get(qid)]
            if names:
                result.facts["architectural_style"] = ", ".join(names)

        for prop in ("P1619", "P571", "P729"):
            year = _first_year(claims, prop)
            if year is not None:
                result.facts["year_built"] = year
                break

        website = _first_string(claims, "P856")
        if website:
            result.facts["website"] = website
        official_name = _first_monolingual(claims, "P1448")
        if official_name:
            result.facts["official_name"] = official_name
        return result


class CommonsClient:
    def __init__(self, settings: Settings, http: SafeHttpClient) -> None:
        self.settings = settings
        self.http = http

    async def search_images(
        self,
        latitude: float,
        longitude: float,
        *,
        radius_m: int = 500,
        limit: int = 10,
    ) -> list[CommonsImage]:
        payload = await self.http.get_json(
            self.settings.commons_api_url,
            params={
                "action": "query",
                "generator": "geosearch",
                "ggscoord": f"{latitude}|{longitude}",
                "ggsradius": max(10, min(radius_m, 10_000)),
                "ggslimit": max(1, min(limit, 30)),
                "ggsnamespace": 6,
                "prop": "imageinfo",
                "iiprop": "url|extmetadata|size|mime",
                "iiurlwidth": 1600,
                "format": "json",
                "formatversion": 2,
            },
            limiter=WIKIMEDIA_LIMITER,
            max_bytes=8 * 1024 * 1024,
        )
        pages = (
            ((payload.get("query") or {}).get("pages") or []) if isinstance(payload, dict) else []
        )
        images: list[CommonsImage] = []
        for page in pages:
            info = (page.get("imageinfo") or [{}])[0]
            mime = str(info.get("mime") or "")
            if mime not in {"image/jpeg", "image/png", "image/webp"}:
                continue
            image_url = info.get("thumburl") or info.get("url")
            if not image_url or not str(image_url).startswith("https://"):
                continue
            metadata = info.get("extmetadata") or {}
            license_name = clean_text((metadata.get("LicenseShortName") or {}).get("value")) or None
            artist = clean_text((metadata.get("Artist") or {}).get("value")) or None
            credit = clean_text((metadata.get("Credit") or {}).get("value")) or None
            description = clean_text((metadata.get("ImageDescription") or {}).get("value")) or None
            attribution = (
                " / ".join(part for part in (artist or credit, license_name) if part) or None
            )
            title = str(page.get("title") or "Commons image")
            page_url = str(info.get("descriptionurl") or page.get("descriptionurl") or "")
            if not page_url:
                page_url = "https://commons.wikimedia.org/wiki/" + quote(title.replace(" ", "_"))
            images.append(
                CommonsImage(
                    title=title,
                    page_url=page_url,
                    image_url=str(image_url),
                    width=int(info.get("thumbwidth") or info.get("width") or 1),
                    height=int(info.get("thumbheight") or info.get("height") or 1),
                    license=license_name,
                    attribution=attribution,
                    description=description,
                    mime=mime,
                )
            )
        return images


def _tokens(value: str) -> set[str]:
    stop = {"the", "of", "and", "at", "in", "a", "an"}
    return {
        token
        for token in re.findall(r"[a-z0-9]+", value.lower())
        if len(token) > 2 and token not in stop
    }


def _valid_qid(value: str) -> bool:
    return bool(re.fullmatch(r"Q\d{1,12}", value))


def _collect_reference_urls(claims: dict[str, Any], output: list[str]) -> None:
    for prop_claims in claims.values():
        if not isinstance(prop_claims, list):
            continue
        for claim in prop_claims:
            for reference in claim.get("references") or []:
                url = ((reference.get("snaks") or {}).get("P854") or [{}])[0]
                value = (url.get("datavalue") or {}).get("value")
                if isinstance(value, str) and value not in output and value.startswith("http"):
                    output.append(value)


def _value_claims(claims: dict[str, Any], prop: str) -> list[dict[str, Any]]:
    output = []
    for claim in claims.get(prop) or []:
        if claim.get("rank") == "deprecated":
            continue
        snak = claim.get("mainsnak") or {}
        if snak.get("snaktype") == "value" and isinstance(snak.get("datavalue"), dict):
            output.append(snak["datavalue"].get("value") or {})
    return output


def _first_quantity(
    claims: dict[str, Any], prop: str, warnings: list[str]
) -> tuple[float, str] | None:
    for value in _value_claims(claims, prop):
        if not isinstance(value, dict):
            continue
        try:
            amount = float(str(value.get("amount", "")).lstrip("+"))
        except ValueError:
            continue
        unit = str(value.get("unit") or "").rsplit("/", 1)[-1]
        if unit:
            return amount, unit
    return None


def _entity_ids(claims: dict[str, Any], prop: str) -> list[str]:
    output: list[str] = []
    for value in _value_claims(claims, prop):
        if isinstance(value, dict):
            qid = value.get("id")
            if isinstance(qid, str) and _valid_qid(qid) and qid not in output:
                output.append(qid)
    return output


def _first_year(claims: dict[str, Any], prop: str) -> int | None:
    for value in _value_claims(claims, prop):
        if isinstance(value, dict) and isinstance(value.get("time"), str):
            year = parse_year(value["time"])
            if year is not None:
                return year
    return None


def _first_string(claims: dict[str, Any], prop: str) -> str | None:
    for value in _value_claims(claims, prop):
        if isinstance(value, str) and value.startswith(("http://", "https://")):
            return value
    return None


def _first_monolingual(claims: dict[str, Any], prop: str) -> str | None:
    for value in _value_claims(claims, prop):
        if isinstance(value, dict) and value.get("text"):
            return str(value["text"])[:200]
    return None
