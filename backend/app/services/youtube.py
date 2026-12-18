import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from requests import PreparedRequest, Response, Session

ALLOWED_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtube-nocookie.com"}
_VIDEO_ID = re.compile(r"[a-zA-Z0-9_-]{1,20}")
_CAPTION_HOSTS = {"www.youtube.com", "youtube.com", "youtubei.googleapis.com"}


class CaptionSession(Session):
    """The transcript library reuses this session for metadata, captions and redirects."""

    def send(self, request: PreparedRequest, **kwargs: Any) -> Response:
        parsed = urlparse(request.url or "")
        if (
            parsed.scheme != "https"
            or parsed.hostname not in _CAPTION_HOSTS
            or parsed.port not in (None, 443)
            or parsed.username is not None
        ):
            raise ValueError("Unexpected caption provider address.")
        kwargs["timeout"] = (5, 30)
        return super().send(request, **kwargs)


def extract_youtube_id(url: str) -> str:
    parsed = urlparse(url.strip())
    if (
        parsed.scheme not in {"http", "https"}
        or (parsed.hostname or "").lower() not in ALLOWED_HOSTS
        or parsed.username is not None
        or parsed.port not in (None, 80, 443)
    ):
        raise ValueError("Expected a supported YouTube link.")
    host = (parsed.hostname or "").lower()
    if host == "youtu.be":
        video_id = parsed.path.strip("/").split("/")[0]
    elif parsed.path == "/watch":
        video_id = parse_qs(parsed.query).get("v", [""])[0]
    else:
        parts = [part for part in parsed.path.split("/") if part]
        video_id = parts[1] if len(parts) >= 2 and parts[0] in {"embed", "shorts", "live"} else ""
    if not _VIDEO_ID.fullmatch(video_id):
        raise ValueError("Could not identify a valid YouTube video ID in this URL.")
    return video_id


def fetch_youtube_transcript(video_id: str) -> tuple[list[dict], str | None]:
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError as exc:
        raise RuntimeError("youtube-transcript-api is not installed.") from exc
    if not _VIDEO_ID.fullmatch(video_id):
        raise ValueError("Invalid YouTube video ID.")
    with CaptionSession() as session:
        session.max_redirects = 3
        tracks = list(YouTubeTranscriptApi(http_client=session).list(video_id))
        if not tracks:
            return [], None
        # Auto-caption language is a useful signal for the original audio track.
        native = next((t for t in tracks if t.is_generated), tracks[0])
        transcript = next((t for t in tracks if t.language_code == native.language_code), native).fetch()
    segments = []
    for index, snippet in enumerate(transcript.snippets):
        segments.append(
            {
                "segment_index": index,
                "text": snippet.text.replace("\n", " ").strip(),
                "start": float(snippet.start),
                "end": float(snippet.start + snippet.duration),
                "speaker": None,
            }
        )
    return segments, getattr(transcript, "language_code", None)
