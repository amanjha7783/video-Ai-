"""Loopback-only launcher for the built laptop UI and existing embedded API."""
import os
from pathlib import Path
import re

from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.staticfiles import StaticFiles


def configure_laptop(app, settings, dist: Path, tailnet_host: str = ""):
    if (
        settings.environment != "development"
        or settings.worker_mode != "embedded"
        or settings.storage_backend != "local"
        or settings.database_url != "sqlite:///./videomind.db"
        or settings.llm_api_key
        or settings.llm_base_url
        or settings.supabase_url
        or settings.supabase_service_role_key.get_secret_value()
        or len(settings.secret_key) < 32
        or settings.secret_key.startswith(("replace-this", "change-this"))
        or settings.whisper_device != "cpu"
    ):
        raise RuntimeError("Laptop mode requires the private local .env example, a random secret, CPU, SQLite, local storage, and no cloud endpoints.")
    if not (dist / "index.html").is_file():
        raise RuntimeError("Build the frontend before starting laptop mode.")
    hosts = ["127.0.0.1", "localhost"]
    if tailnet_host:
        if len(tailnet_host) > 253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2,}ts\.net", tailnet_host):
            raise RuntimeError("Invalid exact Tailscale hostname.")
        hosts.append(tailnet_host)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts, www_redirect=False)
    # Mount last so all registered API and documentation routes take precedence.
    app.mount("/", StaticFiles(directory=dist, html=True), name="laptop-ui")
    return app


def main():
    import uvicorn
    from app.core.config import settings
    from app.main import app

    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    configure_laptop(app, settings, dist, os.environ.get("VIDEOMIND_LAPTOP_TAILNET_HOST", ""))
    uvicorn.run(app, host="127.0.0.1", port=8000, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
