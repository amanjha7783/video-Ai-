# Private laptop hosting (Windows)

No paid hosting, card, cloud account, public port forwarding or API key is needed. The laptop must remain awake, powered and connected when you access it. Electricity and internet are not included in the zero hosting bill. This is a **private development/personal instance**, not a hardened multi-tenant public deployment.

## 1. Prerequisites and isolated checkout

Install Git, Python 3.13, Node.js 24 LTS (with npm), and FFmpeg with FFprobe on PATH. If they are missing, Windows Package Manager can install them. Run just the missing packages and reopen PowerShell afterward:

```powershell
winget install --exact --id Git.Git
winget install --exact --id Python.Python.3.13
winget install --exact --id OpenJS.NodeJS.LTS
winget install --exact --id Gyan.FFmpeg
```

Use a fresh checkout for this setup; do not overwrite an existing database or an existing project folder. These commands assume the laptop launcher has been checked out in the current repository. A fresh checkout has its own database and does not migrate existing accounts or videos.

```powershell
py -3.13 scripts/laptop.py doctor
Get-CimInstance Win32_ComputerSystem | Select-Object Model,TotalPhysicalMemory
```

Plan for at least 8 GB RAM (16 GB recommended for simultaneous model work) and plenty of free storage (15–20 GB recommended; the setup checks for at least 8 GiB). Performance depends on CPU, RAM and video duration. No GPU is required. The laptop installs the CPU PyTorch wheel; Whisper uses the multilingual base model and INT8 CPU processing by default. Optional Qwen3.5 2B weights are about 1.3 GB; Whisper and multilingual embeddings download on first use. These are estimates, not performance guarantees.

## 2. One-time setup

```powershell
py -3.13 scripts/laptop.py setup
```

This creates a separate backend virtual environment and a fresh local config if absent; generates a random secret without printing it; installs CPU media/AI dependencies; installs and checksum-verifies the optional local Qwen model; builds a same-origin React bundle; and checks the Python dependencies. It leaves existing config files untouched. The launcher refuses non-local settings (external database/worker/storage, remote model credentials, default secret, GPU configuration). Do not change a working existing database configuration to use this mode; use a fresh checkout instead.

For a low-memory computer, run `setup --transcription-only` and `verify --transcription-only`. Full AI translation and generated notes are not guaranteed without Qwen. Optional OCR can be configured separately using the Windows OCR instructions in the README; verify the reported OCR languages and do not assume OCR is available merely because video processing works.

## 3. Start and verify

First terminal:

```powershell
py -3.13 scripts/laptop.py start
```

Open http://127.0.0.1:8000/ and create a local account. Both the built UI and API use this origin and the SQLite database persists in the backend directory. The process binds to loopback, not Wi-Fi or the public internet. Keep it open; Ctrl+C stops it. Start again after restarting the laptop; there is no automatic startup service.

Second terminal:

```powershell
py -3.13 scripts/laptop.py verify
```

This checks the frontend, API, SQLite-backed readiness, embedded worker, local storage and the configured LLM provider, and prints the media/OCR capability report. It does not prove that a real video processes successfully.

## 4. End-to-end acceptance test

While any dependency security finding is unresolved, use only your own trusted clips on the loopback server. Do not expose its port or use a public tunnel.

1. Register/sign in. Upload a short, clear English MP4 with a known spoken sentence (e.g. “Today's topic is computer networks. A router forwards packets between networks.”).
2. Wait until the video is ready. Compare the original transcript with the spoken sentence and check timestamps. Upload a short Hindi clip too; confirm the original transcript uses Hindi, not English translation. For repeatable accuracy measurement, record a reference transcript, count substitutions/deletions/insertions and report word error rate on each clip; no accuracy threshold is guaranteed before measurement.
3. Translate the Hindi transcript to English and verify the meaning and timestamps. Confirm the health endpoint reports local AI, not a paid endpoint.
4. Generate study notes; compare key statements to the recording. If using board/slide footage, confirm the gallery extracts the relevant frames without obvious duplicates. Check OCR separately if configured.
5. Download a transcript PDF and a notes PDF; open both, verify legibility and Hindi/English characters and timestamps.
6. Stop/restart the server; sign back in and verify the uploaded material is still present.

## 5. Security gate and optional private remote access

Run the actual local dependency audit before enabling any remote access. The audit uses a separate scanner environment and checks the installed backend packages plus frontend dependencies, following the repository's CI gates:

```powershell
py -3.13 scripts/laptop.py audit
```

If it reports a vulnerability or cannot complete, keep the instance on localhost. Do not ignore or suppress a finding, and do not open your router/firewall. An upstream patched release may be needed; update the affected package only after verifying the advisory and run the tests and audit again.

After the audit is clean and the local acceptance test passes, an optional Tailscale Personal account and installed clients on your laptop and phone can provide private HTTPS without purchasing a domain or forwarding a router port. Keep tailnet access limited to accounts/devices you trust. HTTPS certificates and MagicDNS need to be enabled in the tailnet. Get the laptop's exact machine hostname from the Tailscale client (for example, `my-laptop.example-tailnet.ts.net`), stop the normal launcher, and run:

```powershell
py -3.13 scripts/laptop.py start --tailnet-host my-laptop.example-tailnet.ts.net
```

Replace the example with the real hostname. This reruns the audit before starting, permits only that exact Host and loopback names, and still binds at 127.0.0.1. In another terminal, once the launcher is ready:

```powershell
tailscale serve --bg http://127.0.0.1:8000
tailscale serve status
```

Open the HTTPS address printed by Tailscale from the signed-in phone. If permissions or HTTPS setup prompts appear, complete them on the device; verify that an unapproved device cannot connect. Stop exposure with `tailscale serve reset` and stop the launcher. Do not use Funnel, public port forwarding, or an anonymous tunnel for this private deployment. The app still requires its own login. This remote access procedure has not been exercised on the user's laptop.

Official reference: https://tailscale.com/docs/reference/tailscale-cli/serve
