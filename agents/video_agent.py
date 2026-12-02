"""YouTube metadata research.

No watch-page scraping and no caption downloading. Facts are extracted only from
the uploader's published title/description and are marked low-confidence.
"""

from __future__ import annotations

from core.confidence import claim_confidence
from core.config import Settings
from core.domain import Claim, ResearchBundle, ResolvedLocation, SourceRecord, VideoRecord
from core.errors import SourceUnavailableError
from core.provenance import reliability_for
from core.text import extract_documented_facts
from sources.youtube import YouTubeClient, extract_video_text


class VideoAgent:
    name = "video"

    def __init__(self, settings: Settings, youtube: YouTubeClient) -> None:
        self.settings = settings
        self.youtube = youtube
        self.max_videos = 5

    async def research(self, location: ResolvedLocation, location_id: str) -> ResearchBundle:
        bundle = ResearchBundle()
        if not self.youtube.configured:
            bundle.warnings.append(
                "YouTube Data API key is not configured; video metadata was not collected. "
                "Transcripts are never scraped."
            )
            return bundle
        query = f"{location.name} architecture building campus"
        try:
            videos = await self.youtube.search(query, max_results=self.max_videos)
        except SourceUnavailableError as exc:
            bundle.warnings.append(exc.message)
            return bundle
        for video in videos:
            bundle.videos.append(
                VideoRecord(
                    video_id=video.video_id,
                    title=video.title,
                    channel=video.channel,
                    published_at=video.published_at,
                    url=video.url,
                    description=video.description,
                    transcript_available=False,
                )
            )
            source = SourceRecord(
                kind="youtube",
                url=video.url,
                title=video.title[:500],
                publisher=video.channel,
                license="YouTube Terms of Service (metadata only)",
                attribution=f"YouTube video by {video.channel or 'unknown channel'}",
                reliability=reliability_for("youtube"),
                metadata={
                    "video_id": video.video_id,
                    "channel": video.channel,
                    "published_at": video.published_at,
                    "transcript_fetched": False,
                },
            )
            bundle.sources.append(source)
            text = extract_video_text(video)
            for fact in extract_documented_facts(text)[:6]:
                bundle.claims.append(
                    Claim(
                        subject_type="location",
                        subject_id=location_id,
                        field=fact["field"],
                        value=fact["value"],
                        status="estimated",
                        confidence=round(min(0.45, claim_confidence([source])), 4),
                        source_ids=[source.source_id],
                        snippet=fact.get("snippet"),
                        notes=(
                            "Extracted from uploader-provided video metadata; "
                            "video content itself was not verified."
                        ),
                    )
                )
        if videos:
            bundle.warnings.append(
                "Transcripts require an authorized captions API or user-supplied text; "
                "none were fetched."
            )
        return bundle
