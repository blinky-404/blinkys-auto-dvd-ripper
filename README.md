# Blinky's Auto DVD Ripper

A zero-touch, self-hosted DVD & Blu-ray ripping, encoding, and automatic media-organizing stack built for home servers (**CasaOS**, **TrueNAS SCALE**, **Portainer**, **Debian**, and **Ubuntu**).

Insert a disc and walk away: **MakeMKV** rips the main feature and ejects the disc, **HandBrake** compresses it with hardware acceleration, and the **Modular Organizer + Local AI Vision** identifies the movie or TV show, verifies its runtime, protects audio tracks, and files it cleanly into a Plex/Jellyfin-ready `Title (Year)/Title (Year).mp4` library.

---

## Dashboard Preview

<img width="1919" height="727" alt="Screenshot 2026-12-01 195218" src="https://github.com/user-attachments/assets/38104429-04c8-428a-aa70-ce700ac0c515" />


---

## Core Features

### 1. Zero-Touch Disc Ripping & Encoding
* **Automatic Rip & Eject:** Insert any DVD or Blu-ray—MakeMKV automatically rips titles meeting your minimum length cutoff (configurable in the Web UI) and ejects the tray when finished.
* **Automatic HandBrake Encoding:** A post-conversion hook triggers HandBrake to encode raw `.mkv` rips into high-compatibility `.mp4` files using your server's hardware acceleration (**Intel/AMD VAAPI**, **NVIDIA NVENC**, **Intel QSV**, or CPU) while respecting your **Max CPU Cap**.
* **Multi-Drive Support:** Supports both **Sequential Queue** mode (recommended for USB drives) and **Parallel** ripping across multiple optical drives.

### 2. Accurate Movie & TV Identification (2-of-4 Anti-Mislabeling Guard)
* **Database Lookup + Runtime Verification:** Queries **TMDB** (and optional **OMDb**) and cross-checks the database runtime against the video file's actual duration (`±4 minutes`) so bonus features or wrong sequels never overwrite real movies.
* **AI Disc-Label Cleanup:** Automatically expands DVD shorthand (such as `'N'` -> `'and'`), separates smashed words, and fixes studio spelling typos before searching TMDB.
* **Hardware-Aware Local AI Vision (0 MB Idle RAM):** When a disc label is cryptic or unreadable, the organizer extracts video snapshots and runs local vision models via **Ollama** (`moondream`, `gemma3:4b`)—starting Ollama on demand and unloading it immediately so it uses **0 MB RAM when idle** (with optional Google Gemini cloud fallback).
* **CPU-Smart Queueing (`_AI_HOLD`):** Defers heavy AI Vision scans automatically whenever CPU load is above `70%` so ripping and encoding never stutter.

### 3. Audio Protection & Quality Quarantines
* **Silent File Quarantine (`quarantine/no_audio/`):** Automatically detects 0-audio rips before they reach your media library.
* **DTS / PCM Auto-Rescue (`quarantine/audio_problems/`):** Converts incompatible DTS or legacy PCM tracks to clean AAC audio and optionally preserves an untouched `.mkv` audio backup.
* **Quality & Short-Clip Routing:** Filters low-resolution/low-bitrate files into `quarantine/low_quality/` and routes featurettes/extras cleanly into `short_videos/`.

### 4. Dedicated TV Series Mode (100% Automatic Default & Pre-HandBrake Staging)
- **1-Click Dashboard Mode Slider (`Movies` <-> `TV Series`):** Automatically adjusts MakeMKV's minimum rip length to **15 minutes** in TV Mode and restores your saved Movie cutoff when switched back.
- **Guided Box-Set Session OR 100% Automatic Mode:** Enter **Show Name**, **Season #**, and **Next Episode #** (auto-incrementing across multi-disc box sets) or let the organizer auto-detect `S01E01` / disc labels, routing episodes cleanly into `Show Name (Year)/Season 01/Show Name (Year) - S01E01.mp4`.
- **Box-Set Failsafes:** Built-in disc-order reminder banner, `(disc, drive, track)` batch sorting for dual drives, TMDB episode runtime filtering (isolating "Play All" tracks to `quarantine/tv_review/` and bonus clips to `short_videos/`), and strict no-overwrite protection.

### 5. Web Control Center (`:8090`) & Built-In File Manager (`:8091`)
* **Live Dashboard:** Monitor active rip/encode/organizer status, folder counts, CPU/RAM usage, and recent activity in real time.
* **Setup & Feature Toggles:** Configure TMDB/OMDb keys, AI Vision models (with automatic hardware compatibility detection and live terminal install progress), MakeMKV minimum rip length, CPU caps, GPU acceleration, and daily schedules—no config file editing required.
* **Full Audit Trail & Diagnostics:** View live logs for MakeMKV, Audio Rescue, HandBrake, Organizer, and a complete **Rename History Log** (`rename_history.log` + per-movie `_info.txt` receipts), or export a single `.TXT` diagnostic report.
* **Test Player & 1-Click Updates:** Preview ripped videos right in your browser and update the stack to the latest release with one click.

---

## Service Ports

Once running, open **`http://<YOUR-SERVER-IP>:8090`** in your browser:

| Service | Port | Purpose |
| :--- | :--- | :--- |
| **Web Control Center (`ripper-ui`)** | **`8090`** | **Main Dashboard** — settings, AI model installer, logs, test player, and updater |
| **Built-in File Manager** | **`8091`** | Browse, rename, move, or download finished movies in your browser |
| **MakeMKV Web VNC** | **`5800`** | Optical disc ripper interface (optional — ripping runs automatically) |
| **HandBrake Web VNC** | **`5801`** | Video encoder queue interface (optional — encoding runs automatically) |

---

## Easy Installation (Choose Your Platform)

### Option A: TrueNAS SCALE / Portainer / CasaOS (No Terminal Needed — YAML Paste)
Because `ripper-ui` publishes a pre-built container image (`ghcr.io/blinky-404/blinkys-auto-dvd-ripper-ui:latest`), you can deploy all 4 containers by pasting **`docker-compose.yml`** directly:
1. Copy the contents of **`docker-compose.yml`** from this repository.
2. **TrueNAS SCALE:** Go to **Apps -> Discover Apps -> Custom App -> Install via YAML**, name it `dvd-ripper`, paste the YAML, and change `/DATA` to your storage pool path (e.g., `/mnt/tank/media`) if needed.
   - **Portainer:** Go to **Stacks -> Add Stack -> Web editor**, paste `docker-compose.yml`, and click **Deploy the stack**.
   - **CasaOS:** Click **+** on the App grid -> **Import** -> paste `docker-compose.yml` -> **Submit**.
3. Wait 1–2 minutes for all 4 containers to start, then open **`http://<YOUR-SERVER-IP>:8090`**. All folders, default config, and HandBrake hooks initialize automatically on first boot.

### Option B: Debian / Ubuntu / Linux Server (3 Terminal Commands)
Cloning the repository enables the **1-Click Web UI Updater** inside **Setup & Toggles**:
```bash
git clone https://github.com/blinky-404/blinkys-auto-dvd-ripper.git
cd blinkys-auto-dvd-ripper
docker compose up -d
```
*(Optional: To store media outside `/DATA`, run `DATA_DIR=/mnt/storage docker compose up -d`.)*

---

## Recommended Beginner Settings (Quick Guide)

After opening **Setup & Toggles** at **`http://<YOUR-SERVER-IP>:8090`**, these starter settings work best for most home servers:

| Setting | Recommended Value | Why It Helps Beginners |
| :--- | :--- | :--- |
| **TMDB Read Access Token** | *Your free TMDB v4 token* | Lets the organizer look up official movie/TV titles, release years, and runtimes automatically. |
| **Identification Mode** | **Database + AI Fallback** | Fast database matching first; only wakes up AI Vision when a disc label is cryptic or unreadable. |
| **Local AI Vision Model** | **`gemma3:4b`** (or **`moondream`** on 4 GB RAM) | Reads title cards and credits from video frames when disc names are missing—uses **0 MB RAM** when idle. |
| **MakeMKV Min Rip Length** | **`35`–`40` mins** (Movies) / **`15` mins** (TV) | Skips trailers, studio logos, and short DVD extras before ripping so you save drive time and disk space. |
| **Organizer Short-Clip Cutoff** | **`45` mins** (Checked) | Keeps bonus featurettes separated into `short_videos/` instead of cluttering your main movie library. |
| **Quarantine Silent Files & Auto-Convert DTS** | **Checked (`On`)** | Prevents silent/broken rips from reaching Plex/Jellyfin and converts DTS/PCM tracks to universal AAC audio. |
| **GPU Acceleration** | **AMD / Intel VAAPI** (or **NVIDIA NVENC**) | Offloads video encoding to your iGPU/GPU for much faster encodes and cooler CPU temperatures. |
| **Max CPU Cap** | **`75%`–`80%`** | Keeps your server responsive for Plex streaming and CasaOS/TrueNAS tasks while HandBrake encodes. |
| **Multi-Drive Mode** | **Sequential Queue** | Prevents USB bus bottlenecks if you plug in more than one external DVD/Blu-ray drive. |

---

## Hardware Passthrough (Optical Drives & GPU)

**Automatic Optical Drive Detection:** The stack automatically detects and mounts available DVD/Blu-ray drives out of the box—most users will not need to manually edit device paths in `docker-compose.yml`.

If you are troubleshooting a custom host setup or enabling hardware video encoding, verify exposed devices with:

```bash
ls -la /dev/sr* /dev/sg* /dev/dri 2>/dev/null
```

* **Optical Drives (`/dev/sr*`, `/dev/sg*`):** Detected and mounted automatically for MakeMKV. If your host assigns unusual SCSI nodes or requires manual mapping, see the official [`jlesage/docker-makemkv` Device Guide](https://github.com/jlesage/docker-makemkv).
* **GPU Hardware Acceleration (`/dev/dri`):** HandBrake uses `/dev/dri` when available for Intel QSV and AMD/Intel VAAPI encoding (and falls back cleanly to CPU encoding if no GPU is passed through). See the official [`jlesage/docker-handbrake` Hardware Acceleration Guide](https://github.com/jlesage/docker-handbrake) for host driver details.

---

## Folder Layout

```text
/DATA/ripper_media/
├── raw/                        # Temporary MakeMKV .mkv rips (auto-cleaned after encoding)
├── to_organize/                # Encoded .mp4 files queued for identification & sorting
├── finished/                   # Plex / Jellyfin ready: Movie Title (Year)/Movie Title (Year).mp4 (or Show (Year)/Season 01/)
├── short_videos/               # Bonus features & short clips below the Organizer runtime cutoff
└── quarantine/
    ├── no_audio/               # Rips detected with 0 audio tracks
    ├── low_quality/            # Rips below minimum resolution/bitrate thresholds
    └── audio_problems/         # Untouched .mkv backups from DTS/PCM audio rescues
```

---

## Version History

- **v2.4.2 (Bug Fix):** Preserved season numbers from `SxxDxx` disc labels before stripping track tags in `tv_organizer.py` so multi-season box sets route to the right season folder.

- **v2.5.10 (Bug Fix):** Made 100% Automatic TV Mode the default with an auto-saving toggle slider, added a pre-HandBrake raw season organizer (`raw/Show (Year)/Season 01/`) that reads internal MKV titles on generic `DVD_VIDEO` discs and quarantines oversized Play-All tracks before encoding, added AI disc-label expansion, TMDB v3/v4 dual-key support, and auto-scrolling log panes.
- **v2.4.0:** Added Dashboard `Movies` <-> `TV Series` mode slider with dual rip-length profiles, Guided & 100% Automatic TV box-set episode routing (`Show (Year)/Season 01/Show - S01E01`), dual-drive disc sorting, "Play All" & collision quarantine, exact-title TMDB ranking with local AI tie-breaking, no-overwrite protection for multi-feature discs, and collapsible **Advanced Settings & Custom AI Prompts** with a key-safe **Return to Defaults** button.
* **`v2.3.1` (Bug Fix):** Fixed `write_conf()` settings persistence, native Docker socket CPU cap updates, and MakeMKV minimum rip length `.env` synchronization.
* **`v2.3.0`:** Refactored organizer and Web UI into clean single-purpose modules with automated unit tests, AI disc-label shorthand/typo cleanup, full Rename History audit log & UI card, MakeMKV minimum rip length control, live AI pull terminal output, first-boot auto-setup, and public `ghcr.io` YAML deployment support.
* **`v2.2.0`:** Added 1-Click Web UI Updater, hardware-compatible AI model filtering, 0 MB idle RAM Ollama lifecycle, and diagnostic `.TXT` report exports.

---

## Security & Network Access
* **Keep Ports Local (LAN / VPN Only):** Ports **`8090`** (Web Control Center) and **`8091`** (File Manager) do not enforce external login authentication by default. Keep them accessible only on your local home network or behind a VPN (such as Tailscale or WireGuard)—do **not** port-forward them to the public internet.

---

## Credits & Acknowledgments

* **MakeMKV Container:** Powered by [`jlesage/makemkv`](https://github.com/jlesage/docker-makemkv)
* **HandBrake Container:** Powered by [`jlesage/handbrake`](https://github.com/jlesage/docker-handbrake)
* **Built-In File Manager:** Powered by [`filebrowser/filebrowser`](https://github.com/filebrowser/filebrowser)
* **Media & Audio Processing:** Powered by [FFmpeg & ffprobe](https://ffmpeg.org)
* **Local & Cloud AI Vision:** Powered by [Ollama](https://ollama.com) and [Google Gemini](https://google.dev)
* **Movie & TV Metadata:** Powered by [The Movie Database (TMDB)](https://themoviedb.org), [OMDb](https://omdbapi.com), and [TVmaze](https://tvmaze.com)
* **AI-Assisted / Vibe-Coded Development:** Built collaboratively through iterative AI-assisted ('vibe-coded') engineering for home-lab simplicity, modular reliability, and zero-touch automation.
