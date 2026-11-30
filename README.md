# Blinky's Auto DVD Ripper (`v2.3.0`)

A fully automated, zero-touch DVD & Blu-ray ripping, encoding, and media-organization stack built for Docker hosts (CasaOS, Debian, Ubuntu, TrueNAS, Unraid) with a modern Web Control Center.

---

## What's New in `v2.3.0`
- **Clean Modular Architecture:** Split monolithic scripts into single-purpose, unit-tested modules (`platform_utils.py`, `media_probe.py`, `metadata_lookup.py`, `ai_vision.py`, `voting_engine.py`, `file_router.py`, `hardware.py`, `docker_ctrl.py`) with automated tests in `tests/test_modular.py`.
- **2-of-4 Anti-Mislabeling Consensus:** Requires at least **2 independent matching factors** (Database Title, Runtime `±4m`, Primary Local AI Vision, Secondary Local AI Vision) before naming any movie. Unverified discs route safely to `finished/<Title> (Unmatched)/` alongside a 2×2 snapshot grid (`_AI_preview.jpg`).
- **Hardware-Aware On-Demand Local AI Vision:** Automatically detects host CPU/RAM/GPU compatibility, streams live download percentages and ETA when pulling Ollama vision models, passes cleaned filename clues to AI prompts, and keeps Ollama at **0 MB idle RAM**.
- **Streamlined 4-Folder Media Lifecycle:** Consolidates storage into `raw/`, `to_organize/` (with CPU-safe `_AI_HOLD` queueing), `finished/`, and `quarantine/` (`no_audio/`, `low_quality/`, and `audio_problems/` automatic raw MKV rescue), creating `short_videos/` lazily only when triggered.
- **Dashboard Command Center & 1-Click Updates:** Color-coded pipeline cards that open directly into their respective File Manager folders, live container status pills, searchable Media Test Player, and 1-Click Web UI updates.

---

## Project Architecture (`v2.3.0`)

```text
blinkys-auto-dvd-ripper/
├── docker-compose.yml              # Full stack (MakeMKV, HandBrake, FileBrowser, Control Center)
├── scripts/
│   ├── organize-rips.py            # Thin coordinator (~75 lines)
│   ├── platform_utils.py           # Config, logging, CPU load, file locking, & path helpers
│   ├── media_probe.py              # ffprobe stream inspection, audio audit, & quality gates
│   ├── metadata_lookup.py          # TMDB / TVmaze / MusicBrainz queries & runtime verification
│   ├── ai_vision.py                # 2x2 snapshot grids, filename-clue prompts, & Ollama runner
│   ├── voting_engine.py            # 2-of-4 confirmation voting & _AI_HOLD CPU protection
│   ├── file_router.py              # Folder routing, raw MKV cleanup, & audio-problem rescue
│   └── handbrake-post-conversion.sh
├── webui/
│   ├── app.py                      # FastAPI HTTP router & background watcher
│   ├── hardware.py                 # Host drive, GPU, RAM/CPU detection & model compatibility
│   ├── docker_ctrl.py              # Docker Engine API wrapper, log filter, & 1-click updater
│   └── templates/index.html        # Dark-mode Web Control Center & 8-card User Guide
└── tests/
    └── test_modular.py             # Automated unit test suite
```

---

## Streamlined 4-Folder Pipeline
1. **`raw/`** — Temporary MakeMKV `.mkv` rips (retained until the encoded `.mp4` passes audio verification, then automatically deleted).
2. **`to_organize/`** — HandBrake output queue awaiting organization (tagged `_AI_HOLD` in place if host CPU load is `>= 70%`).
3. **`finished/`** — Confirmed movies (`Title (Year)/Title (Year).mp4` + `_info.txt`) and `(Unmatched)` rips with `_AI_preview.jpg`.
4. **`quarantine/`** — Media defects only:
   - `quarantine/no_audio/` — Encoded files with 0 audio tracks.
   - `quarantine/audio_problems/` — Untouched original `.mkv` rips rescued from `raw/` when an encode fails audio.
   - `quarantine/low_quality/` — Files below minimum resolution (`300p`) or bitrate (`400 kbps`).

---

## Quick Start
1. Clone this repository onto your Docker host and configure `docker-compose.yml` paths (`SYSTEM_DIR`, `MEDIA_DIR`, and `/dev/sr0`).
2. Start the stack:
   ```bash
   docker compose up -d --build
   ```
3. Open **`http://<your-server-ip>:8090`** in your browser:
   - Enter your **TMDB Read Access Token** in **Setup & Toggles** and click **Save Settings**.
   - *(Optional)* Select hardware-compatible **Local AI Vision** models and click **Install Selected Local AI Models**.
   - Insert a DVD or Blu-ray — MakeMKV, HandBrake, and the modular Organizer handle the rest automatically.
