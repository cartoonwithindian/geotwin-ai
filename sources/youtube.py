"""YouTube Data API adapter.

Metadata only. Transcripts are NOT scraped from watch pages. A transcript is
used only when supplied through a permitted API/authorized upload, which this
deployment does not configure by default.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.config import Settings
from core.errors import SourceUnavailableError
from core.rate_limit import AsyncRateLimiter
from sources.http import SafeHttpClient

YOUTUBE_LIMITER = AsyncRateLimiter(0.5)
_YOUTUBE_API = "https://www.googleapis.com/youtube/v3"


@dataclass
class YouTubeVideo:
    video_id: str
    title: str
    channel: str | None
    published_at: str | None
    url: str
    description: str | None


class YouTubeClient:
    def __init__(self, settings: Settings, http: SafeHttpClient) -> None:
        self.settings = settings
        self.http = http

    @property
    def configured(self) -> bool:
        return self.settings.youtube_api_key is not None

    async def search(self, query: str, *, max_results: int = 5) -> list[YouTubeVideo]:
        if not self.configured:
            raise SourceUnavailableError(
                "YouTube Data API key is not configured; video discovery skipped."
            )
        assert self.settings.youtube_api_key is not None
        payload = await self.http.get_json(
            f"{_YOUTUBE_API}/search",
            params={
                "part": "snippet",
                "type": "video",
                "maxResults": max(1, min(max_results, 10)),
                "q": query,
                "key": self.settings.youtube_api_key.get_secret_value(),
            },
            limiter=YOUTUBE_LIMITER,
            max_bytes=4 * 1024 * 1024,
        )
        if not isinstance(payload, dict):
            raise SourceUnavailableError("YouTube returned an unexpected response.")
        videos: list[YouTubeVideo] = []
        for item in payload.get("items") or []:
            snippet = item.get("snippet") or {}
            video_id = (
                (item.get("id") or {}).get("videoId") if isinstance(item.get("id"), dict) else None
            )
            if not video_id:
                continue
            videos.append(
                YouTubeVideo(
                    video_id=str(video_id),
                    title=str(snippet.get("title") or "Untitled video")[:300],
                    channel=(
                        str(snippet["channelTitle"])[:200] if snippet.get("channelTitle") else None
                    ),
                    published_at=snippet.get("publishedAt"),
                    url=f"https://www.youtube.com/watch?v={video_id}",
                    description=(
                        str(snippet.get("description"))[:2000]
                        if snippet.get("description")
                        else None
                    ),
                )
            )
        return videos


def extract_video_text(video: YouTubeVideo) -> str:
    """Text a video uploader explicitly published (title + description)."""
    return " ".join(part for part in (video.title, video.description) if part)
