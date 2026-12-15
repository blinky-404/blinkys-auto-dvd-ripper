"""Optical drive, GPU acceleration, and Ollama AI model compatibility detection."""
import os
import re
import glob
import shutil
import subprocess

SYSTEM_DIR = os.environ.get("SYSTEM_DIR", "/DATA/ripper_system")
MEDIA_DIR = os.environ.get("MEDIA_DIR", "/DATA/ripper_media")


def detect_hardware():
    drives = []
    for sr in sorted(glob.glob("/dev/sr*")):
        name = os.path.basename(sr)
        m_path = f"/sys/block/{name}/device/model"
        model = open(m_path).read().strip() if os.path.exists(m_path) else "Optical Drive"
        drives.append({"device": sr, "model": model})
    dmesg_bin = "/bin/dmesg" if os.path.exists("/bin/dmesg") else (
        "/usr/bin/dmesg" if os.path.exists("/usr/bin/dmesg") else ""
    )
    dmesg = (
        subprocess.run([dmesg_bin], capture_output=True, text=True).stdout[-8000:]
        if dmesg_bin else ""
    )
    usb_warn = bool(
        re.search(r"(reset high-speed USB|error -71|error -110|over-current)", dmesg, re.I)
    )
    gpus = ["cpu"]
    if os.path.exists("/dev/dri"):
        gpus += ["qsv", "vaapi"]
    if subprocess.run(["which", "nvidia-smi"], capture_output=True).returncode == 0:
        gpus.append("nvenc")

    recent_events = []
    for lf in ("organizer.log", "audio_audit.log"):
        lp = os.path.join(SYSTEM_DIR, "logs", lf)
        if os.path.exists(lp):
            try:
                with open(lp, "r", errors="ignore") as f:
                    lines = [x.strip() for x in f.readlines()[-4:]]
                    recent_events.extend([x for x in lines if x])
            except Exception:
                pass
    recent_events = sorted(recent_events)[-6:]

    ram_gb = 0
    if os.path.exists("/proc/meminfo"):
        mem_kb = sum(
            int(l.split().pop(1))
            for l in open("/proc/meminfo")
            if l.startswith("MemTotal:")
        )
        ram_gb = round(mem_kb / (1024 * 1024), 1)

    return {
        "drives": drives,
        "usb_power_warning": usb_warn,
        "available_gpus": gpus,
        "ram_gb": ram_gb,
        "cpu_cores": os.cpu_count() or 1,
        "recent_events": recent_events,
    }


def sys_metrics():
    os.makedirs(MEDIA_DIR, exist_ok=True)
    du = shutil.disk_usage(MEDIA_DIR)
    free_gb = round(du.free / (1024**3), 1)
    total_gb = round(du.total / (1024**3), 1)
    disk_pct = round(((du.total - du.free) / du.total) * 100, 1) if du.total else 0.0
    load1 = os.getloadavg()[0]
    cores = os.cpu_count() or 1
    cpu_pct = min(100.0, round((load1 / cores) * 100, 1))
    return {
        "cpu_pct": cpu_pct,
        "disk_pct": disk_pct,
        "free_gb": free_gb,
        "total_gb": total_gb,
    }


def installed_ai_models():
    m_dir = os.path.join(SYSTEM_DIR, "ollama", "models", "manifests")
    found = []
    for r, _, fs in os.walk(m_dir):
        if fs:
            found.append(os.path.basename(r))
    return sorted(set(found))
