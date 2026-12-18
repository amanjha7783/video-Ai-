from __future__ import annotations

import hashlib
import io
import json
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app.core.config import settings
from app.services import slide_extractor
from app.services.media import save_upload
from app.services.providers import direct_url, get_provider, get_system_capabilities
from app.services.youtube import CaptionSession, extract_youtube_id


@pytest.mark.parametrize(
    ("contents", "mime", "expected"),
    [
        (b"", "video/mp4", 400),
        (b"not a video", "video/mp4", 415),
        (b"RIFF1234AVI ", "video/mp4", 415),
        (b"\x00\x00\x00\x18ftypisom", "text/html", 415),
        (b"\x00\x00\x00\x18ftypisom" + bytes(1024**2), "video/mp4", 413),
    ],
    ids=["empty", "bad-header", "mismatch", "html", "oversize-stream"],
)
def test_invalid_upload_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contents: bytes, mime: str, expected: int
) -> None:
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    file = UploadFile(io.BytesIO(contents), headers=Headers({"content-type": mime}))
    path = tmp_path / "video.mp4"
    with pytest.raises(HTTPException) as caught:
        save_upload(file, path)
    assert caught.value.status_code == expected
    assert not path.exists()


def test_upload_hash_and_exclusive_create(tmp_path: Path) -> None:
    contents = b"\x00\x00\x00\x18ftypisom" + bytes(1024**2)
    path = tmp_path / "video.mp4"
    assert save_upload(UploadFile(io.BytesIO(contents)), path) == (
        len(contents),
        hashlib.sha256(contents).hexdigest(),
    )
    with pytest.raises(FileExistsError):
        save_upload(UploadFile(io.BytesIO(b"wrong")), path)
    assert path.read_bytes() == contents


def test_chunked_multipart_limit_applies_before_handler() -> None:
    # Keep this independent of a deployment's upload size; the production limit can be hundreds of MiB.
    app = FastAPI()

    @app.post("/upload", max_body_size=1024, form_limits={"max_files": 1, "max_fields": 0})
    def ingest(file: UploadFile) -> None:
        pytest.fail("oversized upload reached the route")

    chunks = [
        b'--test\r\nContent-Disposition: form-data; name="file"; filename="test.mp4"\r\n\r\n',
        bytes(1024),
        b"\r\n--test--\r\n",
    ]
    with TestClient(app) as client:
        response = client.post(
            "/upload", content=iter(chunks), headers={"Content-Type": "multipart/form-data; boundary=test"}
        )
    assert "content-length" not in response.request.headers
    assert response.status_code == 413


def test_production_extractor_egress_policy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "isolated_extractor_egress", False)
    url = "https://youtu.be/abcdefghijk"
    youtube = get_provider(url)
    assert extract_youtube_id(url) == "abcdefghijk"
    with pytest.raises(ValueError, match="isolated worker"):
        youtube.download(url, str(tmp_path / "source.mp4"))
    with pytest.raises(ValueError, match="isolated worker"):
        get_provider("https://vimeo.com/123")
    capabilities = get_system_capabilities()
    assert capabilities["yt_dlp"]["enabled"] is False
    assert "path" not in capabilities["ffmpeg"]
    monkeypatch.setattr(settings, "isolated_extractor_egress", True)
    assert get_provider("https://vimeo.com/123").name == "generic_extractor"


def test_caption_redirect_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    send = MagicMock()
    monkeypatch.setattr(requests.Session, "send", send)
    with CaptionSession() as session:
        with pytest.raises(ValueError, match="Unexpected caption provider"):
            session.get("https://example.invalid/track")
        send.assert_not_called()
        session.get("https://www.youtube.com/watch?v=abcdefghijk")
    assert send.call_args.kwargs["timeout"] == (5, 30)


@pytest.mark.parametrize("redirect", ["https://internal.invalid/clip.mp4", "http://public.invalid/other.mp4"])
def test_private_or_downgrade_redirect_never_connected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, redirect: str
) -> None:
    def resolve(hostname: str, *_: object) -> list:
        ip = "10.0.0.1" if hostname == "internal.invalid" else "8.8.8.8"
        return [(0, 0, 0, "", (ip, 443))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    connections = MagicMock()
    response = connections.return_value.getresponse.return_value.__enter__.return_value
    response.status = 302
    response.getheader.return_value = redirect
    monkeypatch.setattr(direct_url, "HTTPSConnection", connections)
    monkeypatch.setattr(direct_url, "HTTPConnection", connections)
    with pytest.raises(ValueError):
        get_provider("https://public.invalid/clip.mp4").download(
            "https://public.invalid/clip.mp4", str(tmp_path / "media.mp4")
        )
    assert connections.call_count == 1
    assert not (tmp_path / "media.mp4").exists()


@pytest.mark.parametrize(
    ("width", "duration"),
    [(0, 1), (10**8, 1), (1280, "NaN"), (1280, "Infinity"), (1280, 10**8)],
)
def test_unsafe_probe_metadata(monkeypatch: pytest.MonkeyPatch, width: int, duration: str | int) -> None:
    metadata = {"streams": [{"width": width, "height": 720, "duration": 1}], "format": {"duration": duration}}
    monkeypatch.setattr(
        slide_extractor.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=json.dumps(metadata))
    )
    with pytest.raises(ValueError):
        slide_extractor.get_video_info("synthetic.mp4")
