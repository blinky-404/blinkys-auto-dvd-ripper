# ==============================================================================
# Blinky's Auto DVD Ripper v2.5.10 — Modular FastAPI Control Center Router
# ==============================================================================
import os
import json
import time
import threading
import subprocess
from datetime import datetime
from fastapi import FastAPI, Request, Query
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse, FileResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from apscheduler.schedulers.background import BackgroundScheduler

from hardware import SYSTEM_DIR, MEDIA_DIR, detect_hardware, sys_metrics, installed_ai_models
from docker_ctrl import (
    apply_handbrake_bypass,
    docker_sock,
    apply_makemkv_min_rip,
    get_container_states, restart_container_worker,
    pull_ollama_models_worker, collect_logs,
    check_repo_update, trigger_stack_update,
)

CONF_FILE = os.path.join(SYSTEM_DIR, "config", "organizer.conf")
LOG_DIR = os.path.join(SYSTEM_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)

app = FastAPI(title="Blinky's Auto DVD Ripper")
templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")
scheduler = BackgroundScheduler()
ACTION_STATE = {"task": "System", "status": "idle", "detail": "All controls ready", "updated": ""}


UI_DEFAULTS = {
    "IDENTIFY_MODE": "db_then_ai",
    "PRIMARY_DB": "tmdb",
    "TMDB_TOKEN": "",
    "AI_PROVIDER": "local_ollama",
    "LOCAL_AI_MODEL": "gemma3:4b",
    "SECONDARY_AI_MODEL": "moondream",
    "AI_API_KEY": "",
    "ENABLE_SILENT_QUARANTINE": "true",
    "ENABLE_DTS_CONVERSION": "true",
    "ENABLE_RAW_AUDIO_BACKUP": "true",
    "SKIP_HANDBRAKE": "false",
    "MIN_RIP_MINS": "10",
    "ENABLE_RUNTIME_CHECK": "true",
    "MIN_RUNTIME_MINS": "45",
    "ENABLE_QUALITY_SORT": "true",
    "MIN_VIDEO_HEIGHT": "300",
    "MIN_VIDEO_BITRATE_KBPS": "400",
    "ENABLE_UNMATCHED_SNAPSHOTS": "true",
    "SAVE_MOVIE_INFO_TXT": "true",
    "AUTO_ORGANIZE_ENABLED": "false",
    "AUTO_ORGANIZE_TIME": "03:00",
    "GPU_ACCEL": "cpu",
    "MAX_CPU_PERCENT": "100",
    "DRIVE_MODE": "sequential",
    "MAX_CONCURRENT_DRIVES": "2",
    "DISC_MODE": "movie",
    "TV_AUTO_MODE": "true",
    "TV_SHOW_NAME": "",
    "TV_SEASON": "1",
    "TV_NEXT_EPISODE": "1",
    "TV_AVG_RUNTIME": "0",
    "TV_MIN_RIP_MINS": "15",
    "AI_PROMPT_VISION": "",
    "AI_PROMPT_LABEL_CLEANUP": "",
}

def read_conf():
    cfg = dict(UI_DEFAULTS)
    if os.path.exists(CONF_FILE):
        with open(CONF_FILE, encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    cfg[k.strip()] = v.strip().strip("'").strip('"')
    return cfg


def write_conf(updates: dict):
    updates = {k: (','.join(str(x) for x in v) if isinstance(v, list) else v) for k, v in updates.items()}
    lines = open(CONF_FILE).readlines() if os.path.exists(CONF_FILE) else []
    if lines and not lines[-1].endswith('\n'):
        lines[-1] += '\n'
    seen, new_lines = set(), []
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in updates:
                val = str(updates[k])
                fmt = val if val.lower() in ("true", "false") or val.isdigit() else f'"{val}"'
                new_lines.append(f"{k}={fmt}\n")
                seen.add(k)
                continue
        new_lines.append(line)
    for k, v in updates.items():
        if k not in seen:
            fmt = str(v) if str(v).lower() in ("true", "false") or str(v).isdigit() else f'"{v}"'
            new_lines.append(f"{k}={fmt}\n")
    os.makedirs(os.path.dirname(CONF_FILE), exist_ok=True)
    with open(CONF_FILE, "w", encoding="utf-8") as f:
        f.writelines(new_lines)
    sync_scheduler()


def run_organizer_job():
    subprocess.Popen(["/app/scripts/organize-rips.sh"])


def sync_scheduler():
    cfg = read_conf()
    scheduler.remove_all_jobs()
    if cfg.get("AUTO_ORGANIZE_ENABLED", "true").lower() == "true":
        t = cfg.get("AUTO_ORGANIZE_TIME", "03:00")
        hr, mn = (t.split(":") + ["00"])[:2]
        scheduler.add_job(run_organizer_job, "cron", hour=int(hr), minute=int(mn), id="daily_org")


def _bootstrap_first_run():
    for sub in (
        "raw", "to_organize", "finished",
        "quarantine/no_audio", "quarantine/low_quality", "quarantine/audio_problems",
    ):
        os.makedirs(os.path.join(MEDIA_DIR, sub), exist_ok=True)
    for sys_sub in ("config", "logs", "filebrowser", "makemkv", "handbrake/hooks"):
        os.makedirs(os.path.join(SYSTEM_DIR, sys_sub), exist_ok=True)
    if not os.path.exists(CONF_FILE):
        write_conf(dict(UI_DEFAULTS))
    hook_src = "/app/scripts/handbrake-post-conversion.sh"
    hook_dst = os.path.join(SYSTEM_DIR, "handbrake", "hooks", "post_conversion.sh")
    if os.path.exists(hook_src) and not os.path.exists(hook_dst):
        import shutil
        shutil.copyfile(hook_src, hook_dst)
        os.chmod(hook_dst, 0o755)


@app.on_event("startup")
def on_startup():
    _bootstrap_first_run()
    if not scheduler.running:
        scheduler.start()
    sync_scheduler()


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request, "ports": {
        "makemkv": os.environ.get("MAKEMKV_PORT", "5800"),
        "handbrake": os.environ.get("HANDBRAKE_PORT", "5801"),
        "filebrowser": os.environ.get("FILEBROWSER_PORT", "8091"),
    }})


@app.get("/api/status")
def api_status():
    hw = detect_hardware()
    vext = (".mp4", ".mkv", ".m4v", ".avi", ".mov")
    counts = {
        k: len([
            f for r, _, fs in os.walk(os.path.join(MEDIA_DIR, k))
            if "/." not in r
            for f in fs if not f.startswith(".") and f.lower().endswith(vext)
        ])
        for k in ("raw", "to_organize", "finished", "quarantine")
    }
    containers, hb_progress = get_container_states()
    return {
        "hardware": hw,
        "counts": counts,
        "hb_progress": hb_progress,
        "sys": sys_metrics(),
        "ai_models": installed_ai_models(),
        "containers": containers,
        "tv_status": {
            "mode": read_conf().get("DISC_MODE", "movie"),
            "auto": read_conf().get("TV_AUTO_MODE", "true").lower() != "false",
            "show": read_conf().get("TV_SHOW_NAME", ""),
            "season": max(1, int(read_conf().get("TV_SEASON", "1") or 1)),
            "next_ep": max(1, int(read_conf().get("TV_NEXT_EPISODE", "1") or 1)),
            "busy": counts["raw"] > 0 or any(os.path.exists(f"/proc/{x}/comm") and open(f"/proc/{x}/comm").read().strip() in ("makemkvcon", "HandBrakeCLI") for x in os.listdir("/proc") if x.isdigit()),
            "staged": counts["to_organize"],
        },
    }


def _organizer_lock_active():
    lp = "/tmp/organize-rips.lock"
    if not os.path.exists(lp):
        return False
    try:
        import fcntl
        with open(lp, "w") as fp:
            fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fp, fcntl.LOCK_UN)
            return False
    except BlockingIOError:
        return True
    except Exception:
        return False


@app.get("/api/action_status")
def api_action_status():
    if _organizer_lock_active():
        return {
            "task": "Organizer",
            "status": "running",
            "detail": "Inspecting & identifying files (AI Vision / DB)...",
            "updated": datetime.now().strftime("%H:%M:%S"),
        }
    return ACTION_STATE


@app.post("/api/restart/{name}")
def restart_container(name: str):
    if name not in ("makemkv", "handbrake", "ripper-filebrowser"):
        return JSONResponse({"ok": False, "error": "Invalid container"}, status_code=400)
    threading.Thread(target=restart_container_worker, args=(name, ACTION_STATE), daemon=True).start()
    return {"ok": True}


@app.post("/api/organize")
def trigger_organize():
    def _do_org():
        ts = lambda: datetime.now().strftime("%H:%M:%S")
        ACTION_STATE.update({"task": "Organizer", "status": "running", "detail": "Inspecting & identifying files...", "updated": ts()})
        try:
            r = subprocess.run(["/app/scripts/organize-rips.sh"], capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout or f"Exit {r.returncode}").strip().splitlines()[-1])
            ACTION_STATE.update({"task": "Organizer", "status": "success", "detail": "Completed cleanly", "updated": ts()})
        except Exception as ex:
            ACTION_STATE.update({"task": "Organizer", "status": "error", "detail": str(ex)[:80], "updated": ts()})

    threading.Thread(target=_do_org, daemon=True).start()
    return {"ok": True}



TABS_FILE = os.path.join(SYSTEM_DIR, "config", "custom_tabs.json")

DEFAULT_TABS = [
    {"id": "mkv", "label": "MakeMKV", "url": "http://{host}:" + os.environ.get("MAKEMKV_PORT", "5800"), "mode": "embed", "enabled": True, "system": True},
    {"id": "hb", "label": "HandBrake", "url": "http://{host}:" + os.environ.get("HANDBRAKE_PORT", "5801"), "mode": "embed", "enabled": True, "system": True},
    {"id": "files", "label": "File Manager", "url": "http://{host}:" + os.environ.get("FILEBROWSER_PORT", "8091"), "mode": "embed", "enabled": True, "system": True},
]

def _read_tabs():
    if os.path.exists(TABS_FILE):
        try:
            data = json.load(open(TABS_FILE, encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except Exception:
            pass
    return [dict(t) for t in DEFAULT_TABS]

def _write_tabs(tabs):
    os.makedirs(os.path.dirname(TABS_FILE), exist_ok=True)
    with open(TABS_FILE, "w", encoding="utf-8") as f:
        json.dump(tabs, f, indent=2)

@app.get("/api/tabs")
def get_tabs():
    return _read_tabs()

@app.post("/api/tabs")
async def save_tabs(request: Request):
    items = await request.json()
    if not isinstance(items, list):
        return JSONResponse({"ok": False, "error": "Invalid payload"}, status_code=400)
    cleaned = []
    seen_ids = set()
    for idx, t in enumerate(items):
        if not isinstance(t, dict):
            continue
        tid = "".join(c for c in str(t.get("id") or f"tab_{idx}") if c.isalnum() or c in ("_", "-"))[:32] or f"tab_{idx}"
        if tid in seen_ids:
            tid = f"{tid}_{idx}"
        seen_ids.add(tid)
        lbl = str(t.get("label") or "Custom Tab").strip()[:36]
        url = str(t.get("url") or "").strip()
        if url and not (url.startswith("http://") or url.startswith("https://") or url.startswith(":")):
            url = "http://{host}" + (url if url.startswith("/") else "/" + url)
        if url.startswith(":"):
            url = "http://{host}" + url
        mode = "external" if str(t.get("mode", "embed")).lower() == "external" else "embed"
        cleaned.append({
            "id": tid,
            "label": lbl or "Custom Tab",
            "url": url,
            "mode": mode,
            "enabled": bool(t.get("enabled", True)),
            "system": bool(t.get("system", False)),
        })
    _write_tabs(cleaned)
    return {"ok": True, "tabs": cleaned}


@app.get("/api/config")
def get_config():
    cfg = read_conf()
    for secret_k in ("TMDB_TOKEN", "TMDB_API_KEY", "AI_API_KEY", "GEMINI_API_KEY"):
        if cfg.get(secret_k):
            cfg[secret_k] = "********"
    return cfg



@app.post("/api/mode")
async def switch_disc_mode(request: Request):
    data = {k: v for k, v in (await request.json()).items() if v != "********"}
    mode = "tv" if str(data.get("mode", "movie")).lower() == "tv" else "movie"
    cfg = read_conf()
    upd = {"DISC_MODE": mode}
    if mode == "tv":
        upd["TV_AUTO_MODE"] = "true"
    write_conf(upd)
    rip_mins = cfg.get("TV_MIN_RIP_MINS", "15") if mode == "tv" else cfg.get("MIN_RIP_MINS", "40")
    apply_makemkv_min_rip(rip_mins)
    return {"ok": True, "mode": mode, "applied_rip_mins": rip_mins}

@app.post("/api/config/reset")
async def reset_config_defaults():
    cur = read_conf()
    preserved = {k: cur[k] for k in ("TMDB_TOKEN", "TMDB_API_KEY", "AI_API_KEY", "GEMINI_API_KEY") if cur.get(k)}
    reset_vals = dict(UI_DEFAULTS)
    reset_vals.update(preserved)
    write_conf(reset_vals)
    apply_makemkv_min_rip(reset_vals.get("MIN_RIP_MINS", "40"))
    return {"ok": True}

@app.post("/api/config")
async def save_config(request: Request):
    data = {k: v for k, v in (await request.json()).items() if v != "********"}
    if False: pass
    elif data.get("DISC_MODE") == "tv" and data.get("TV_SHOW_NAME"):
        try:
            from tv_organizer import lookup_tmdb_tv_season
            m = lookup_tmdb_tv_season(data["TV_SHOW_NAME"], int(data.get("TV_SEASON") or 1), data.get("TMDB_TOKEN", ""))
            data["TV_AVG_RUNTIME"] = str(int(round(m["avg_runtime"]))) if (m and m.get("avg_runtime")) else "0"
        except Exception:
            data["TV_AVG_RUNTIME"] = "0"
    write_conf(data)
    cpu_pct = int(data.get("MAX_CPU_PERCENT", 100))
    if 10 <= cpu_pct < 100:
        cpus = round((os.cpu_count() or 2) * (cpu_pct / 100.0), 2)
        for cname in ("handbrake", "makemkv"):
            docker_sock("POST", f"/containers/{cname}/update", body=json.dumps({"NanoCpus": int(cpus * 1e9)}))
    if "SKIP_HANDBRAKE" in data:
        apply_handbrake_bypass(str(data["SKIP_HANDBRAKE"]).lower() == "true")
    if "MIN_RIP_MINS" in data:
        apply_makemkv_min_rip(data["MIN_RIP_MINS"])
    return {"ok": True}


@app.post("/api/ai/install")
async def ai_install(request: Request):
    data = {k: v for k, v in (await request.json()).items() if v != "********"}
    m1 = (data.get("model") or "gemma3:4b").strip()
    m2 = (data.get("secondary_model") or "").strip()
    models = list(dict.fromkeys([m for m in (m1, m2) if m and m.lower() != "none"]))
    state_file = os.path.join(LOG_DIR, "ai_install.json")
    threading.Thread(target=pull_ollama_models_worker, args=(models, state_file), daemon=True).start()
    return {"ok": True, "message": f"Starting download for {', '.join(models)}..."}


@app.get("/api/ai/install-status")
def ai_install_status():
    state_file = os.path.join(LOG_DIR, "ai_install.json")
    if not os.path.exists(state_file):
        return {"active": False, "pct": 0, "text": ""}
    try:
        return json.load(open(state_file))
    except Exception:
        return {"active": False, "pct": 0, "text": ""}


@app.get("/api/logs")
def get_logs():
    return collect_logs()


@app.get("/api/logs/export")
def export_logs(sections: str = "makemkv,audio,handbrake,organizer", save_server: bool = False):
    data = collect_logs()
    chosen = [s.strip() for s in sections.split(",") if s.strip() in data]
    report = f"=== Blinky's Auto DVD Ripper Diagnostic Report ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')}) ===\n\n"
    for s in chosen:
        report += f"--- [{s.upper()}] ---\n{data[s]}\n\n"
    if save_server:
        out_dir = os.path.join(MEDIA_DIR, "finished")
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, f"ripper_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt")
        with open(out, "w", encoding="utf-8") as wf:
            wf.write(report)
    return PlainTextResponse(report, headers={"Content-Disposition": "attachment; filename=ripper_report.txt"})


@app.get("/api/media/list")
def list_media():
    items = []
    for folder in ("raw", "to_organize", "finished", "quarantine"):
        base = os.path.join(MEDIA_DIR, folder)
        for r, _, fns in os.walk(base):
            for fn in sorted(fns):
                if fn.lower().endswith((".mp4", ".mkv", ".m4v")):
                    full = os.path.join(r, fn)
                    items.append({"folder": folder, "rel": os.path.relpath(full, MEDIA_DIR), "name": fn, "mb": round(os.path.getsize(full) / (1024 * 1024), 1)})
    return items


@app.get("/api/media/stream")
def stream_media(path: str = Query(...)):
    full = os.path.abspath(os.path.join(MEDIA_DIR, path))
    if not full.startswith(os.path.abspath(MEDIA_DIR)) or not os.path.exists(full):
        return JSONResponse({"error": "Not found"}, status_code=404)
    if full.lower().endswith(".mp4"):
        return FileResponse(full, media_type="video/mp4")
    proc = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", full, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-c:a", "aac", "-b:a", "128k", "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1"], stdout=subprocess.PIPE)
    return StreamingResponse(iter(lambda: proc.stdout.read(65536), b""), media_type="video/mp4")


@app.get("/api/update-log")
def get_update_log():
    lp = os.path.join(LOG_DIR, "update.log")
    return {"log": open(lp, encoding="utf-8", errors="ignore").read() if os.path.exists(lp) else ""}

@app.get("/api/check-update")
def check_update():
    return check_repo_update()


@app.post("/api/update-stack")
def update_stack():
    ok, msg = trigger_stack_update()
    return {"ok": True, "message": msg} if ok else JSONResponse({"ok": False, "error": msg}, status_code=400)


def _finished_watcher_loop():
    trig = os.path.join(MEDIA_DIR, "to_organize", ".trigger_organizer")
    while True:
        try:
            time.sleep(2)
            try:
                import sys; sys.path.insert(0, "/app/scripts"); from raw_organizer import stamp_raw_disc_modes, organize_raw_discs; stamp_raw_disc_modes(); organize_raw_discs()
            except Exception:
                pass
            if os.path.exists(trig):
                try:
                    os.remove(trig)
                except OSError:
                    pass
                subprocess.run(["python3", "/app/scripts/organize-rips.py"], check=False)
        except Exception as e:
            print(f"[WATCHER ERROR] {e}", flush=True)
            time.sleep(5)


threading.Thread(target=_finished_watcher_loop, daemon=True).start()

_c0 = read_conf(); apply_handbrake_bypass(_c0.get("SKIP_HANDBRAKE", "false") == "true"); apply_makemkv_min_rip(_c0.get("TV_MIN_RIP_MINS", "15") if _c0.get("DISC_MODE", "movie") == "tv" else _c0.get("MIN_RIP_MINS", "40"))
