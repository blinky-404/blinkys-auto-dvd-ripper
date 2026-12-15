"""Shared paths, config persistence, file locking, and structured logging."""
import os
import fcntl
from contextlib import contextmanager
from datetime import datetime

SYSTEM_DIR = os.environ.get("SYSTEM_DIR", "/DATA/ripper_system")
MEDIA_DIR = os.environ.get("MEDIA_DIR", "/DATA/ripper_media")
CONF_FILE = os.path.join(SYSTEM_DIR, "config", "organizer.conf")
LOG_FILE = os.path.join(SYSTEM_DIR, "logs", "organizer.log")
AUDIO_LOG = os.path.join(SYSTEM_DIR, "logs", "audio_audit.log")

DEFAULTS = {
    "IDENTIFY_MODE": "db_then_ai",
    "PRIMARY_DB": "tmdb",
    "TMDB_TOKEN": "",
    "ENABLE_UNMATCHED_SNAPSHOTS": "true",
    "AI_PROVIDER": "local_ollama",
    "LOCAL_AI_MODEL": "gemma3:4b",
    "SECONDARY_AI_MODEL": "moondream",
    "AI_API_KEY": "",
    "GEMINI_API_KEY": "",
    "ENABLE_SILENT_QUARANTINE": "true",
    "ENABLE_RUNTIME_CHECK": "true",
    "MIN_RUNTIME_MINS": "45",
    "ENABLE_QUALITY_SORT": "true",
    "MIN_VIDEO_HEIGHT": "300",
    "MIN_VIDEO_BITRATE_KBPS": "400",
    "SAVE_MOVIE_INFO_TXT": "true",
    "LOG_MAX_LINES": "500",
}


def ensure_dirs():
    os.makedirs(os.path.join(SYSTEM_DIR, "logs"), exist_ok=True)
    subs = [
        "raw",
        "to_organize",
        "finished",
        "quarantine/no_audio",
        "quarantine/low_quality",
        "quarantine/audio_problems",
    ]
    for sub in subs:
        os.makedirs(os.path.join(MEDIA_DIR, sub), exist_ok=True)


def load_conf():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONF_FILE):
        with open(CONF_FILE, encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip().strip("'").strip('"')
    return cfg


def log(msg, max_lines=500):
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n"
    print(line, end="")
    lines = []
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    lines.append(line)
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        f.writelines(lines[-max_lines:])


def current_cpu_pct():
    try:
        load1 = os.getloadavg()[0][0]
        cores = os.cpu_count() or 1
        return round(min(100.0, (load1 / cores) * 100.0), 1)
    except Exception:
        return 0.0


@contextmanager
def single_instance_lock(lock_path="/tmp/organize-rips.lock"):
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    fp = open(lock_path, "w")
    try:
        fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield True
    except BlockingIOError:
        yield False
    finally:
        try:
            fcntl.flock(fp, fcntl.LOCK_UN)
            fp.close()
        except Exception:
            pass


def log_rename_event(stage, src_name, dst_name, note=""):
    os.makedirs(os.path.join(SYSTEM_DIR, "logs"), exist_ok=True)
    hist_path = os.path.join(SYSTEM_DIR, "logs", "rename_history.log")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    suffix = f" ({note})" if note else ""
    line = f"[{ts}] [{stage}] {src_name} -> {dst_name}{suffix}\n"
    with open(hist_path, "a", encoding="utf-8") as f:
        f.write(line)
    return line.strip()
