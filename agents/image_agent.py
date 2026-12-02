"""Legally accessible architectural image processing.

Only Wikimedia Commons images with license metadata are downloaded. OpenCV
measurements describe pixels, not architecture; they are never converted into
"the building has X floors" claims.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import mimetypes
from collections import Counter
from typing import Any

import cv2
import numpy as np
from PIL import Image
from PIL.ExifTags import TAGS

from core.config import Settings
from core.domain import ImageRecord, ResearchBundle, ResolvedLocation, SourceRecord
from core.errors import SourceUnavailableError
from core.provenance import reliability_for
from core.rate_limit import WIKIMEDIA_LIMITER
from sources.http import SafeHttpClient
from sources.mediawiki import CommonsClient

logger = logging.getLogger(__name__)


class ImageAgent:
    name = "image"

    def __init__(
        self,
        settings: Settings,
        commons: CommonsClient,
        http: SafeHttpClient,
    ) -> None:
        self.settings = settings
        self.commons = commons
        self.http = http

    async def research(self, location: ResolvedLocation, project_id: str) -> ResearchBundle:
        bundle = ResearchBundle()
        try:
            candidates = await self.commons.search_images(
                location.latitude,
                location.longitude,
                radius_m=min(1000, self.settings.research_radius_m * 2),
                limit=8,
            )
        except SourceUnavailableError as exc:
            bundle.warnings.append(exc.message)
            return bundle
        if not candidates:
            bundle.warnings.append(
                "No licensed Wikimedia Commons images were found near this location."
            )
            return bundle
        for candidate in candidates:
            try:
                response = await self.http.request(
                    "GET",
                    candidate.image_url,
                    limiter=WIKIMEDIA_LIMITER,
                    max_bytes=min(10, self.settings.max_download_mb) * 1024 * 1024,
                    retries=1,
                    headers={"Accept": "image/jpeg,image/png,image/webp"},
                )
                if response.status_code >= 400:
                    raise SourceUnavailableError(
                        f"Image download returned HTTP {response.status_code}."
                    )
                content_type = response.headers.get("content-type", "").split(";")[0].strip()
                if not content_type.startswith("image/"):
                    raise SourceUnavailableError("Commons returned a non-image payload.")
                sha256 = hashlib.sha256(response.content).hexdigest()
                analysis = await asyncio.to_thread(_analyse_image, response.content)
                if analysis is None:
                    raise SourceUnavailableError("Downloaded image could not be decoded.")
                extension = (
                    {
                        "image/jpeg": ".jpg",
                        "image/png": ".png",
                        "image/webp": ".webp",
                    }.get(content_type)
                    or mimetypes.guess_extension(content_type)
                    or ".img"
                )
                directory = self.settings.images_dir / project_id
                directory.mkdir(parents=True, exist_ok=True)
                stored_path = directory / f"{sha256[:24]}{extension}"
                if not stored_path.exists():
                    await asyncio.to_thread(stored_path.write_bytes, response.content)
                source = SourceRecord(
                    kind="wikimedia_commons",
                    url=candidate.page_url,
                    title=candidate.title[:500],
                    publisher="Wikimedia Commons",
                    license=candidate.license,
                    attribution=candidate.attribution,
                    reliability=reliability_for("wikimedia_commons"),
                    metadata={
                        "image_url": candidate.image_url,
                        "sha256": sha256,
                        "description": candidate.description,
                        "mime": content_type,
                    },
                )
                features = {
                    "analysis": "opencv-measurement-only",
                    "brightness_mean": analysis["brightness_mean"],
                    "contrast_std": analysis["contrast_std"],
                    "edge_density": analysis["edge_density"],
                    "blur_variance": analysis["blur_variance"],
                    "dominant_colors": analysis["dominant_colors"],
                    "exif": analysis["exif"],
                    "note": (
                        "Pixel-level measurements only. They do not establish floor count, "
                        "height, materials or any architectural fact."
                    ),
                }
                bundle.images.append(
                    ImageRecord(
                        title=candidate.title,
                        source_url=candidate.page_url,
                        license=candidate.license,
                        attribution=candidate.attribution,
                        sha256=sha256,
                        width=analysis["width"],
                        height=analysis["height"],
                        stored_path=str(stored_path),
                        features=features,
                    )
                )
                bundle.sources.append(source)
            except SourceUnavailableError as exc:
                bundle.warnings.append(f"Image skipped ({candidate.title[:80]}): {exc.message}")
            except Exception as exc:
                logger.exception("Image processing failed")
                bundle.warnings.append(f"Image processing failed: {exc}")
        if bundle.images:
            bundle.warnings.append(
                "Image features are pixel measurements, not architectural facts. "
                "Image licenses and attribution must be shown by the frontend."
            )
        return bundle


def _analyse_image(content: bytes) -> dict[str, Any] | None:
    array = np.frombuffer(content, dtype=np.uint8)
    image = cv2.imdecode(array, cv2.IMREAD_COLOR)
    if image is None or image.size == 0:
        return None
    height, width = image.shape[:2]
    if width < 16 or height < 16:
        return None
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 100, 200)
    small = cv2.resize(image, (64, 64), interpolation=cv2.INTER_AREA)
    quantized = (small // 32) * 32
    colors = Counter(tuple(int(value) for value in pixel) for row in quantized for pixel in row)
    dominant = [f"#{int(b):02x}{int(g):02x}{int(r):02x}" for (b, g, r), _ in colors.most_common(3)]
    exif: dict[str, Any] = {}
    try:
        with Image.open(io.BytesIO(content)) as pil_image:
            raw_exif = pil_image.getexif()
            for tag_id, value in raw_exif.items():
                tag = TAGS.get(tag_id, str(tag_id))
                if tag in {"Make", "Model", "DateTime", "Orientation", "Software"}:
                    exif[tag] = str(value)[:120]
    except Exception:
        exif = {}
    return {
        "width": int(width),
        "height": int(height),
        "brightness_mean": round(float(np.mean(gray)), 2),
        "contrast_std": round(float(np.std(gray)), 2),
        "edge_density": round(float(np.mean(edges > 0)), 4),
        "blur_variance": round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2),
        "dominant_colors": dominant,
        "exif": exif,
    }
