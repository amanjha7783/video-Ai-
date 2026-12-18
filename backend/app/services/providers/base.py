from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.core.config import settings


def extractors_enabled() -> bool:
    """yt-dlp controls secondary connections, including redirects and CDN requests."""
    return settings.environment.lower() != "production" or settings.isolated_extractor_egress


def require_extractor_egress() -> None:
    if not extractors_enabled():
        raise ValueError("Platform downloads require an isolated worker. Upload the video directly instead.")


class ExtractorLogger:
    """Do not forward extractor logs: they can contain raw URLs, tokens and video details."""

    def debug(self, message: str) -> None:
        pass

    warning = error = debug


@dataclass
class VideoMetadata:
    title: str
    duration: float | None = None
    thumbnail_url: str | None = None
    source_type: str = "url"
    source_url: str = ""
    extractor: str = "unknown"
    width: int | None = None
    height: int | None = None
    filesize: int | None = None


class BaseVideoProvider(ABC):
    """Abstract base provider for video extraction."""

    name: str = "base"

    @abstractmethod
    def can_handle(self, url: str) -> bool:
        """Check if this provider can handle the given URL."""

    @abstractmethod
    def get_metadata(self, url: str) -> VideoMetadata:
        """Extract metadata without necessarily downloading full video."""

    @abstractmethod
    def download(
        self,
        url: str,
        output_path: str,
        progress_callback: Callable[[float, str], None] | None = None,
    ) -> VideoMetadata:
        """Download video to target output_path."""

    def check_prerequisites(self) -> dict[str, Any]:
        """Check runtime dependencies for this provider."""
        return {"ready": True, "details": "No special prerequisites"}


def transfer_guard(limit, callback=None):
    """Limit aggregate media bytes even across separate audio/video streams."""
    seen = {}

    def guard(event):
        size = event.get("downloaded_bytes") or 0
        key = event.get("filename") or "media"
        seen[key] = max(size, seen.get(key, 0))
        if sum(seen.values()) > limit:
            raise ValueError("Provider media exceeds configured download limit.")
        if callback and event.get("status") == "downloading":
            total = event.get("total_bytes") or event.get("total_bytes_estimate") or 0
            callback(min(100, 100 * size / total) if total else 0, "Downloading provider media")

    return guard
