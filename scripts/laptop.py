"""Install and run a private, zero-hosting-cost VideoMind laptop instance.

Run from an ordinary checkout with Python 3.13. No system administrator, cloud
account, GPU, or public listening socket is required by this launcher.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import subprocess
import sys
import urllib.request
import venv

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
BASE_URL = "http://127.0.0.1:8000"
ENV_DIR = BACKEND / ".venv313-laptop"
AUDIT_DIR = BACKEND / ".venv313-audit"
PLACEHOLDER = "SECRET_KEY=replace-this-with-a-long-random-secret"


def venv_python(folder: Path) -> Path:
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(args, cwd=ROOT, env=None, **kwargs):
    return subprocess.run([str(arg) for arg in args], cwd=cwd, env=env, check=True, **kwargs)


def executable(name):
    path = shutil.which(name + ".cmd" if name == "npm" and os.name == "nt" else name)
    if not path:
        raise SystemExit(f"Missing {name}. See docs/laptop-hosting.md, install it, and reopen the terminal.")
    return path


def doctor():
    print(f"OS: {platform.platform()} | CPU: {platform.machine()} | logical cores: {os.cpu_count()}")
    print(f"Python: {sys.version.split()[0]} | Free disk: {shutil.disk_usage(ROOT).free / 2**30:.1f} GiB")
    for name in ("node", "npm", "ffmpeg", "ffprobe", "tesseract"):
        found = shutil.which(name + ".cmd" if name == "npm" and os.name == "nt" else name)
        print(f"{name}: {'found' if found else 'not found'}")


def ensure_env(folder: Path, threads: int):
    """Create only a new local config. Never overwrite an existing secret or database config."""
    target = folder / ".env"
    if target.exists():
        print("Keeping existing backend/.env; the server will validate that it is local-only.")
        return False
    example = (folder / ".env.example").read_text(encoding="utf-8")
    if example.count(PLACEHOLDER) != 1:
        raise SystemExit("Unexpected .env.example secret placeholder; check the example before continuing.")
    example = example.replace(PLACEHOLDER, "SECRET_KEY=" + secrets.token_hex(32))
    values = {
        "MAX_ACTIVE_JOBS_PER_USER": "1",
        "SLIDE_MAX_CONCURRENT_JOBS": "1",
        "WHISPER_THREADS": str(threads),
        "LLM_THREADS": str(threads),
        "CORS_ORIGINS": BASE_URL + ",http://localhost:8000",
    }
    for key, value in values.items():
        example = re.sub(rf"(?m)^{key}=.*$", lambda _: f"{key}={value}", example)
    try:
        with target.open("x", encoding="utf-8") as handle:
            handle.write(example)
    except FileExistsError:
        return False
    return True


def ensure_venv(folder: Path):
    python = venv_python(folder)
    if not python.exists():
        venv.EnvBuilder(with_pip=True).create(folder)
    return python


def setup(transcription_only: bool):
    if sys.version_info[:2] != (3, 13):
        raise SystemExit("Use Python 3.13: py -3.13 scripts/laptop.py setup")
    npm = executable("npm")
    executable("node")
    executable("ffmpeg")
    executable("ffprobe")
    if shutil.disk_usage(ROOT).free < 8 * 2**30:
        raise SystemExit("Less than 8 GiB free. Free space before installing models and dependencies.")
    doctor()
    threads = min(4, max(1, (os.cpu_count() or 2) // 2))
    ensure_env(BACKEND, threads)
    python = ensure_venv(ENV_DIR)
    run([python, "-m", "pip", "install", "--upgrade", "pip>=26.2"], BACKEND)
    run([python, "-m", "pip", "install", "--index-url", "https://download.pytorch.org/whl/cpu", "torch"], BACKEND)
    run([python, "-m", "pip", "install", "-r", "requirements.txt"], BACKEND)
    if not transcription_only:
        run([python, "-m", "pip", "install", "-r", "requirements-local.txt"], BACKEND)
        run([python, "setup_local_model.py"], BACKEND)
    run([python, "-m", "pip", "check"], BACKEND)
    run([python, "-c", "import torch, ctranslate2; assert torch.version.cuda is None; assert 'int8' in ctranslate2.get_supported_compute_types('cpu')"], BACKEND)
    env = dict(os.environ, VITE_API_URL="same-origin", VITE_STORAGE_ORIGIN="")
    run([npm, "ci"], FRONTEND, env=env)
    run([npm, "run", "build"], FRONTEND, env=env)
    print("Setup complete. Run scripts/laptop.py start with the same Python launcher.")


def installed_python():
    python = venv_python(ENV_DIR)
    if not python.is_file():
        raise SystemExit("Run setup first.")
    return python


def audit():
    """Audit the actual local runtime, separately from the scanner. Any error blocks remote mode."""
    python = installed_python()
    if sys.version_info[:2] != (3, 13):
        raise SystemExit("Run the audit with Python 3.13.")
    scanner = ensure_venv(AUDIT_DIR)
    run([scanner, "-m", "pip", "install", "pip-audit==2.10.1"], BACKEND)
    inventory = run([python, "-m", "pip", "list", "--format=json"], BACKEND, capture_output=True).stdout
    pins = run([python, "audit_pins.py"], BACKEND, input=inventory, capture_output=True).stdout
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "pins.txt"
        file.write_bytes(pins)
        run([scanner, "-m", "pip_audit", "--strict", "--no-deps", "--disable-pip", "-r", file, "--progress-spinner", "off"], BACKEND)
    run([executable("npm"), "audit", "--audit-level=high"], FRONTEND)


def valid_tailnet_host(host):
    # No wildcards, ports, paths, or arbitrary public domains.
    return isinstance(host, str) and len(host) <= 253 and bool(re.fullmatch(
        r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2,}ts\.net", host
    ))


def start(tailnet_host=None):
    python = installed_python()
    if not (FRONTEND / "dist" / "index.html").is_file():
        raise SystemExit("Built frontend not found. Run setup first.")
    if tailnet_host:
        if not valid_tailnet_host(tailnet_host):
            raise SystemExit("Provide the exact lowercase machine hostname from Tailscale (*.ts.net).")
        audit()  # Fail closed: never listen in remote mode when the dependency gate fails.
    origins = BASE_URL + ",http://localhost:8000"
    if tailnet_host:
        origins += ",https://" + tailnet_host
    env = dict(os.environ, CORS_ORIGINS=origins, VIDEOMIND_LAPTOP_TAILNET_HOST=tailnet_host or "")
    print(f"VideoMind: {BASE_URL} (loopback only). Press Ctrl+C to stop.")
    run([python, "laptop_server.py"], BACKEND, env=env)


def read_json(path):
    # A local health check must not use an environment-configured HTTP proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(BASE_URL + path, timeout=15) as response:
        return json.load(response)


def verify(transcription_only=False):
    health = read_json("/api/health")
    ready = read_json("/api/ready")
    worker = read_json("/api/ready/worker")
    if health.get("status") != "ok" or ready.get("status") != "ready":
        raise SystemExit("API/database is not ready.")
    if ready.get("worker_mode") != "embedded" or not ready.get("worker_online") or worker.get("status") != "ready":
        raise SystemExit("Embedded worker is not ready; wait and retry.")
    if ready.get("storage") != "local":
        raise SystemExit("Expected local storage.")
    if not transcription_only and health.get("llm_provider") != "local":
        raise SystemExit("Local AI model is not active. Run full setup and restart.")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(BASE_URL + "/", timeout=15) as response:
        if response.status != 200 or "text/html" not in response.headers.get("Content-Type", ""):
            raise SystemExit("Frontend not served.")
    print("PASS: frontend, API, database, embedded worker, local storage.")
    print("LLM provider:", health.get("llm_provider"))
    print("Media and OCR capability report:", json.dumps(read_json("/api/system/capabilities"), ensure_ascii=True))
    print("Real speech, translation, study notes and PDF exports still require a sample video test.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor")
    for name in ("setup", "verify"):
        commands.add_parser(name).add_argument("--transcription-only", action="store_true")
    commands.add_parser("audit")
    commands.add_parser("start").add_argument("--tailnet-host")
    args = parser.parse_args()
    try:
        if args.command == "setup":
            setup(args.transcription_only)
        elif args.command == "verify":
            verify(args.transcription_only)
        elif args.command == "start":
            start(args.tailnet_host)
        elif args.command == "audit":
            audit()
        else:
            doctor()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Command failed (exit {exc.returncode}). Review the preceding output.") from None
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Local setup/verification failed: {exc}") from None
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
