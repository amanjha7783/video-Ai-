from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Optional


@dataclass
class VideoMetadata:
    title: str
    duration: Optional[float] = None
    thumbnail_url: Optional[str] = None
    source_type: str = "url"
    source_url: str = ""
    extractor: str = "unknown"
    width: Optional[int] = None
    height: Optional[int] = None
    filesize: Optional[int] = None


class BaseVideoProvider(ABC):
    """Abstract base provider for video extraction."""

    name: str = "base"

    @abstractmethod
    def can_handle(self, url: str) -> bool:
        """Check if this provider can handle the given URL."""
        pass

    @abstractmethod
    def get_metadata(self, url: str) -> VideoMetadata:
        """Extract metadata without necessarily downloading full video."""
        pass

    @abstractmethod
    def download(
        self,
        url: str,
        output_path: str,
        progress_callback: Optional[Callable[[float, str], None]] = None,
    ) -> VideoMetadata:
        """Download video to target output_path."""
        pass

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
