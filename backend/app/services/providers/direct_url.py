from __future__ import annotations

import ipaddress
import socket
import time
from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlsplit

from app.core.config import settings
from app.services.providers.base import BaseVideoProvider, VideoMetadata


class DirectUrlProvider(BaseVideoProvider):
    """Secure direct HTTP/HTTPS video URL downloader with SSRF protection."""

    name: str = "direct"
    SUPPORTED_EXTENSIONS = frozenset({".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".mpg", ".mpeg"})

    def can_handle(self, url: str) -> bool:
        parsed = urlparse(url.strip())
        if parsed.scheme not in {"http", "https"}:
            return False
        path_lower = parsed.path.lower()
        return any(path_lower.endswith(ext) for ext in self.SUPPORTED_EXTENSIONS)

    def _validate_ssrf_safety(self, url: str) -> tuple[str, int]:
        """Validate that host does not resolve to loopback, private, or metadata IPs."""
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(f"Unsupported URL scheme: {parsed.scheme}. Only HTTP/HTTPS are allowed.")

        hostname = parsed.hostname
        if parsed.username is not None or "\\" in url or any(ord(c) < 32 for c in url):
            raise ValueError("Credentials and control characters are not allowed.")
        if not hostname or "%" in hostname:
            raise ValueError("URL has no hostname.")

        port = 443 if parsed.scheme == "https" else 80

        # Disallow explicit localhost or metadata hostnames
        lowered = hostname.lower()
        if lowered in {"localhost", "127.0.0.1", "::1", "metadata.google.internal"}:
            raise ValueError("Access to internal/loopback hosts is not permitted.")
        if parsed.port not in (None, port):
            raise ValueError("Unexpected public media port.")

        # Resolve IP addresses
        try:
            addr_info = socket.getaddrinfo(hostname, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
        except (socket.gaierror, UnicodeError) as exc:
            raise ValueError("Could not resolve media host.") from exc

        if not addr_info:
            raise ValueError("Could not resolve media host.")

        for entry in addr_info:
            sockaddr = entry[4]
            ip_str = sockaddr[0]
            ip_obj = ipaddress.ip_address(ip_str)

            # Block private, loopback, link-local, multicast, reserved addresses
            if (
                not ip_obj.is_global
                or ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or (
                    isinstance(ip_obj, ipaddress.IPv6Address)
                    and (
                        ip_obj.ipv4_mapped is not None
                        or ip_obj.sixtofour is not None
                        or ip_obj.teredo is not None
                    )
                )
            ):
                raise ValueError("Access to private/internal network addresses is blocked for security.")

        return addr_info[0][4][0], port

    def get_metadata(self, url: str) -> VideoMetadata:
        self._validate_ssrf_safety(url)
        filename = Path(urlparse(url).path).stem
        return VideoMetadata(
            title=filename.replace("_", " ")[:200] or "Public lecture",
            source_type="direct",
            source_url=url,
            extractor="direct",
        )

    def download(self, url, output_path, progress_callback=None):
        meta = self.get_metadata(url)
        limit = settings.slide_max_video_size_mb * 1024 * 1024
        deadline = time.monotonic() + 1800
        for _ in range(6):
            address, port = self._validate_ssrf_safety(url)
            parsed = urlsplit(url)
            connection = HTTPSConnection if parsed.scheme == "https" else HTTPConnection
            with closing(connection(parsed.hostname, port, timeout=30)) as conn:
                # Pin transport to the verified address and retain hostname for TLS and Host.
                conn._create_connection = lambda *a, target=(address, port), **kw: socket.create_connection(
                    target, timeout=30
                )
                path = parsed.path or "/"
                if parsed.query:
                    path += "?" + parsed.query
                conn.request("GET", path, headers={"Accept-Encoding": "identity"})
                with conn.getresponse() as response:
                    if response.status in {301, 302, 303, 307, 308} and response.getheader("Location"):
                        url = urljoin(url, response.getheader("Location"))
                        if parsed.scheme == "https" and urlsplit(url).scheme != "https":
                            raise ValueError("Insecure media redirect.")
                        continue
                    if response.status != 200:
                        raise ValueError(f"Media download returned HTTP {response.status}.")
                    mime = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                    if (
                        mime
                        and not mime.startswith("video/")
                        and mime not in {"application/octet-stream", "binary/octet-stream"}
                    ):
                        raise ValueError("This public link does not return a video.")
                    length = response.getheader("Content-Length", "0")
                    if not length.isascii() or not length.isdigit() or len(length) > 20:
                        raise ValueError("Invalid media size.")
                    total = int(length)
                    if total > limit:
                        raise ValueError("Video exceeds download limit.")
                    size = 0
                    destination = Path(output_path)
                    destination.parent.mkdir(exist_ok=True, parents=True)
                    with destination.open("xb") as output:
                        while chunk := response.read1(128 * 1024):
                            size += len(chunk)
                            if size > limit or time.monotonic() > deadline:
                                raise ValueError("Download exceeded the size or time limit.")
                            output.write(chunk)
                            if progress_callback:
                                progress_callback(size * 100 / total if total else 0, "Downloading media")
                    if not size or (total and size != total):
                        raise ValueError("Incomplete media file.")
                    meta.filesize = size
                    return meta
        raise ValueError("Too many redirects.")
