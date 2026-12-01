# Blinky's Auto DVD Ripper (`v2.3.0`)

A zero-touch DVD & Blu-ray ripping, encoding, and automatic movie-naming stack designed for first-time home server builders (CasaOS, TrueNAS SCALE, Portainer, Debian, and Ubuntu).

Insert a disc — **MakeMKV** rips it, **HandBrake** compresses it to `.mp4`, and the **Modular Organizer + AI Vision** identifies the movie, verifies its runtime, and files it cleanly into `Title (Year)/Title (Year).mp4`.

---

## Which Ports Does It Use?
Once installed, open your browser to **`http://<YOUR-SERVER-IP>:8090`**:

| Service | Port | What It Does |
| :--- | :--- | :--- |
| **Web Control Center (`ripper-ui`)** | **`8090`** | **Your main dashboard** — settings, logs, test player, updates, and embedded file manager |
| **Built-in File Manager** | **`8091`** | Browse, rename, or download ripped movies directly in your browser |
| **MakeMKV Web VNC** | **`5800`** | Disc ripper status (optional — ripping is 100% automatic) |
| **HandBrake Web VNC** | **`5801`** | Video encoder queue (optional — encoding is 100% automatic) |

---

## Easy Installation (Choose Your Server Platform)

### Option A: TrueNAS SCALE / Portainer / CasaOS (No Terminal Needed — YAML Paste)
Because `ripper-ui` publishes a pre-built container image (`ghcr.io/blinky-404/blinkys-auto-dvd-ripper-ui:latest`), you can deploy all 4 containers by pasting **`docker-compose.yml`** directly:
1. Copy the contents of **`docker-compose.yml`** from this repository.
2. **TrueNAS SCALE:** Go to **Apps -> Discover Apps -> Custom App -> Install via YAML**, give it a name (e.g., `dvd-ripper`), paste the YAML, and change `/DATA` to your storage pool path (for example `/mnt/tank/media`) if you don't have a `/DATA` folder.
   - **Portainer:** Go to **Stacks -> Add Stack -> Web editor**, paste `docker-compose.yml`, and click **Deploy the stack**.
   - **CasaOS:** Click the **+** icon on the App grid -> **Import** -> paste `docker-compose.yml` -> **Submit**.
3. Wait 1–2 minutes for all 4 containers to start, then open **`http://<YOUR-SERVER-IP>:8090`**. All folders and HandBrake hooks are created automatically on first boot!

### Option B: Debian / Ubuntu / Linux Server (3 Terminal Commands)
If you want the **1-Click Web UI Update** button enabled inside **Setup & Toggles**, clone the repository onto your server:
```bash
git clone https://github.com
cd blinkys-auto-dvd-ripper
docker compose up -d
```
*(Optional: To store media somewhere other than `/DATA`, run `DATA_DIR=/mnt/storage docker compose up -d`.)*

---

## First-Time Setup Checklist (`http://<YOUR-SERVER-IP>:8090`)
1. Open **Setup & Toggles** -> paste a free **TMDB Read Access Token** -> click **Save Settings**.
2. *(Optional)* Under **Local AI Vision**, pick a hardware-compatible vision model (such as `gemma3:4b`) and click **Install Selected Local AI Models** (uses **0 MB RAM** when idle).
3. Insert a DVD or Blu-ray into your optical drive — MakeMKV will rip it, eject the disc when finished, HandBrake will encode it, and the Organizer will sort it into **`finished/Title (Year)/`**.
