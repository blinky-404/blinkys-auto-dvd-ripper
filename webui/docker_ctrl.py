"""Docker container control, live log streaming, and MakeMKV/HandBrake config sync."""
import os
import re
import glob
import json
import time
import shutil
import subprocess
import urllib.request
from datetime import datetime

SYSTEM_DIR = os.environ.get("SYSTEM_DIR", "/DATA/ripper_system")
MEDIA_DIR = os.environ.get("MEDIA_DIR", "/DATA/ripper_media")
DOCKER_LOCAL = "http:" + "//localhost"
OLLAMA_LOCAL = "http:" + "//127.0.0.1:11434"


def docker_sock(method, path, timeout=5, body=None):
    cmd = ["curl", "-s", "-X", method, "--unix-socket", "/var/run/docker.sock"]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", body]
    cmd.append(f"{DOCKER_LOCAL}{path}")
    res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
    return res.stdout or ""


def _resolve_container(name):
    raw = docker_sock("GET", "/containers/json?all=1")
    try:
        for item in json.loads(raw):
            for n in item.get("Names", []):
                clean = n.lstrip("/")
                if clean == name or clean.endswith("_" + name):
                    return clean
    except Exception:
        pass
    return name

def get_container_states():
    hb_log = docker_sock("GET", "/containers/handbrake/logs?stdout=1&stderr=1&tail=30")
    end_pos = max(
        hb_log.rfind("Conversion ended successfully."),
        hb_log.rfind("Watch folder '/watch' processing terminated."),
    )
    if end_pos > hb_log.rfind("Encoding "):
        hb_log = ""
    pct_match = re.findall(r"(\d+\.\d+)\s*%", hb_log)
    hb_progress = float(pct_match[-1]) if pct_match else 0.0

    containers = {}
    manifests = os.path.join(SYSTEM_DIR, "ollama", "models", "manifests")
    for c in ("makemkv", "handbrake", "ripper-filebrowser", "ripper-ai-vision"):
        raw = docker_sock("GET", f"/containers/{_resolve_container(c)}/json")
        fallback = "ready (0 MB idle)" if os.path.exists(manifests) else "not_installed"
        containers[c] = (
            json.loads(raw).get("State", {}).get("Status", fallback)
            if "State" in raw else fallback
        )
    return containers, hb_progress


def restart_container_worker(name, action_state):
    ts = lambda: datetime.now().strftime("%H:%M:%S")
    action_state.update({"task": name, "status": "running", "detail": "Restarting container...", "updated": ts()})
    res = docker_sock("POST", f"/containers/{_resolve_container(name)}/restart", timeout=20)
    if "error" in res.lower():
        action_state.update({"task": name, "status": "error", "detail": res[:80], "updated": ts()})
    else:
        action_state.update({"task": name, "status": "success", "detail": "Restarted cleanly", "updated": ts()})


def pull_ollama_models_worker(models, state_file):
    term_lines = []

    def save(active, pct, text, log_line=None):
        if log_line:
            clean = "".join(ch for ch in str(log_line) if ch >= " ").strip()
            if clean:
                if term_lines and any(k in clean for k in ("pulling ", "Downloading", "Extracting")) and ":" in clean:
                    prefix = clean.split(":", 1)[0]
                    if term_lines[-1].startswith(prefix + ":"):
                        term_lines[-1] = clean
                    else:
                        term_lines.append(clean)
                else:
                    term_lines.append(clean)
                del term_lines[:-40]
        with open(state_file, "w") as f:
            json.dump({"active": active, "pct": pct, "text": text, "log": "\n".join(term_lines)}, f)

    try:
        save(True, 1, f"Preparing Ollama container for {', '.join(models)}...", "$ docker run -d --name ripper-ai-vision ollama/ollama:latest")
        docker_sock("DELETE", "/containers/ripper-ai-vision?force=true")
        create_body = json.dumps({
            "Image": "ollama/ollama:latest",
            "HostConfig": {
                "Binds": [f"{SYSTEM_DIR}/ollama:/root/.ollama"],
                "PortBindings": {"11434/tcp": [{"HostIp": "127.0.0.1", "HostPort": "11434"}]},
            },
        })
        res = docker_sock("POST", "/containers/create?name=ripper-ai-vision", body=create_body)
        if "No such image" in res:
            save(True, 1, "Pulling ollama/ollama:latest engine image (first-time setup)...", "Unable to find image 'ollama/ollama:latest' locally\nlatest: Pulling from ollama/ollama")
            p = subprocess.Popen(
                ["curl", "-sN", "-X", "POST", "--unix-socket", "/var/run/docker.sock", f"{DOCKER_LOCAL}/images/create?fromImage=ollama/ollama&tag=latest"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
            )
            for raw in p.stdout:
                if not raw.strip():
                    continue
                try:
                    ev = json.loads(raw)
                    lid = ev.get("id", "")
                    st = ev.get("status", "")
                    prog = ev.get("progress", "")
                    line = f"{lid}: {st} {prog}".strip() if lid else st
                    save(True, 2, f"Engine pull: {line}", line)
                except Exception:
                    pass
            p.wait(timeout=1800)
            docker_sock("POST", "/containers/create?name=ripper-ai-vision", body=create_body)
        docker_sock("POST", "/containers/ripper-ai-vision/start")

        for _ in range(30):
            try:
                urllib.request.urlopen(f"{OLLAMA_LOCAL}/api/tags", timeout=1)
                break
            except Exception:
                time.sleep(1)

        for idx, m in enumerate(models):
            save(True, int((idx / len(models)) * 100), f"Pulling {m} ({idx+1}/{len(models)})...", f"$ ollama pull {m}")
            req = urllib.request.Request(
                f"{OLLAMA_LOCAL}/api/pull",
                data=json.dumps({"name": m, "stream": True}).encode(),
                headers={"Content-Type": "application/json"},
            )
            t0, start_bytes = time.time(), None
            with urllib.request.urlopen(req, timeout=3600) as resp:
                for raw in resp:
                    if not raw.strip():
                        continue
                    ev = json.loads(raw.decode("utf-8", errors="ignore"))
                    if ev.get("error"):
                        raise RuntimeError(ev["error"])
                    tot, comp = float(ev.get("total") or 0), float(ev.get("completed") or 0)
                    status = ev.get("status", "downloading")
                    digest = (ev.get("digest") or "").replace("sha256:", "")[:12]
                    if tot > 0:
                        if start_bytes is None:
                            start_bytes, t0 = comp, time.time()
                        frac = min(1.0, comp / tot)
                        overall = int(((idx + frac) / len(models)) * 100)
                        elapsed = max(0.5, time.time() - t0)
                        spd = max(0.0, (comp - start_bytes) / elapsed)
                        eta_s = int((tot - comp) / spd) if spd > 1024 else 0
                        eta_str = f" - ETA {eta_s // 60}m {eta_s % 60:02d}s" if eta_s > 0 else ""
                        bar_w = 20
                        filled = int(frac * bar_w)
                        bar = "█" * filled + "░" * (bar_w - filled)
                        t_line = f"pulling {digest}: {int(frac*100):3d}% ▕{bar}▏ {comp/1e9:.2f} GB/{tot/1e9:.2f} GB  {spd/1048576:.1f} MB/s{eta_str}"
                        save(True, overall, f"Pulling {m} ({idx+1}/{len(models)}): {int(frac*100)}% ({comp/1e9:.2f} / {tot/1e9:.2f} GB - {spd/1048576:.1f} MB/s{eta_str})", t_line)
                    else:
                        t_line = f"{status} {digest}".strip()
                        save(True, int((idx / len(models)) * 100), f"{m} ({idx+1}/{len(models)}): {status}", t_line)
        save(False, 100, f"Installed: {', '.join(models)} (0 Idle RAM - container stopped)", "success — container stopped (0 MB idle RAM)")
    except Exception as ex:
        save(False, 0, f"Error installing models: {ex}", f"ERROR: {ex}")
    finally:
        docker_sock("POST", "/containers/ripper-ai-vision/stop")

def collect_logs():
    spam_re = re.compile(
        r"(Encoding:\s*task|\b\d{1,3}(?:\.\d+)?\s*%|PRGV:|PRGC:|PRGT:|"
        r"Saving\s+\d+\s+titles|xvnc|EncodeManager|VNCSConnST|SConnection|vnc\.sock)",
        re.I,
    )

    def _filter(lines, n=100):
        out = []
        for line in lines:
            clean_l = "".join(ch for ch in line if ch >= " " or ch == "\t").strip()
            if clean_l and not spam_re.search(clean_l):
                out.append(clean_l)
        return "\n".join(out[-n:])

    def _read_tail(p, n=100):
        if not os.path.exists(p):
            return ""
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                return _filter(f.readlines()[-400:], n)
        except Exception:
            return ""

    def _docker_tail(cname, n=100):
        raw = docker_sock("GET", f"/containers/{_resolve_container(cname)}/logs?stdout=1&stderr=1&tail=3000", timeout=3)
        return _filter(raw.splitlines(), n) if raw and "No such container" not in raw else ""

    logs_dir = os.path.join(SYSTEM_DIR, "logs")
    mk_log = _read_tail(os.path.join(logs_dir, "make_mkv.log")) or _docker_tail("makemkv", 80)
    hb_log = (
        _read_tail("/data/system/handbrake/log/hb/conversion.log")
        or _read_tail(os.path.join(logs_dir, "handbrake.log"))
        or _docker_tail("handbrake", 80)
    )
    return {
        "makemkv": mk_log or "No MakeMKV alerts yet.",
        "audio": _read_tail(os.path.join(logs_dir, "audio_audit.log")) or "No audio audits yet.",
        "handbrake": hb_log or "No HandBrake logs yet.",
        "organizer": _read_tail(os.path.join(logs_dir, "organizer.log")) or "No Organizer logs yet.",
        "renames": _read_tail(os.path.join(logs_dir, "rename_history.log")) or "No file renames logged yet.",
    }


def check_repo_update():
    if not os.path.isdir("/repo/.git"):
        return {"ok": False, "error": "Repo mount /repo not found"}
    try:
        subprocess.run(["git", "-C", "/repo", "config", "--global", "--add", "safe.directory", "/repo"], check=False)
        subprocess.run(["git", "-C", "/repo", "fetch", "origin", "main"], check=True, timeout=20, capture_output=True)
        local_sha = subprocess.check_output(["git", "-C", "/repo", "rev-parse", "--short", "HEAD"], text=True).strip()
        remote_sha = subprocess.check_output(["git", "-C", "/repo", "rev-parse", "--short", "origin/main"], text=True).strip()
        msg = subprocess.check_output(["git", "-C", "/repo", "log", "-1", "--pretty=%s", "origin/main"], text=True).strip()
        return {"ok": True, "up_to_date": local_sha == remote_sha, "local": local_sha, "remote": remote_sha, "latest_msg": msg}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def trigger_stack_update():
    if not os.path.isdir("/repo/.git"):
        return False, "Repo mount /repo not found"
    log_path = os.path.join(SYSTEM_DIR, "logs", "update.log")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    try:
        with open(log_path, "w") as lf:
            lf.write("=== Starting Stack Update ===\n[1/4] Pulling latest commits from origin/main...\n")
        subprocess.run(["git", "-C", "/repo", "config", "--global", "--add", "safe.directory", "/repo"], check=False)
        st = os.stat("/repo")
        pull = subprocess.run(["git", "-C", "/repo", "pull", "origin", "main"], check=True, timeout=30, capture_output=True, text=True)
        subprocess.run(["chown", "-R", f"{st.st_uid}:{st.st_gid}", "/repo"], check=False)

        with open(log_path, "a") as lf:
            lf.write(pull.stdout + pull.stderr + "\n[2/4] Syncing modular scripts & HandBrake hooks...\n")
        for qsub in ("no_audio", "low_quality", "audio_problems"):
            os.makedirs(os.path.join(MEDIA_DIR, "quarantine", qsub), exist_ok=True)
        hook_src = "/repo/scripts/handbrake-post-conversion.sh"
        hook_dst = os.path.join(SYSTEM_DIR, "handbrake", "hooks", "gui_disc_rip_terminated.sh")
        if os.path.exists(hook_src):
            os.makedirs(os.path.dirname(hook_dst), exist_ok=True)
            shutil.copyfile(hook_src, hook_dst)
            os.chmod(hook_dst, 0o755)
        for py_src in glob.glob("/repo/scripts/*.py"):
            shutil.copyfile(py_src, os.path.join("/app/scripts", os.path.basename(py_src)))

        info = json.loads(docker_sock("GET", "/containers/ripper-ui/json"))
        host_repo = next((m["Source"] for m in info.get("Mounts", []) if m.get("Destination") == "/repo"), "")
        proj_name = info.get("Config", {}).get("Labels", {}).get("com.docker.compose.project", "blinkys-auto-dvd-ripper")
        with open(log_path, "a") as lf:
            lf.write(f"[3/4] Launching detached Docker Compose rebuild from {host_repo}...\n")
        docker_sock("DELETE", "/containers/ripper-updater?force=true")
        if "No such image" in docker_sock("GET", "/images/docker:cli/json"):
            docker_sock("POST", "/images/create?fromImage=docker&tag=cli", timeout=180)
        create_payload = json.dumps({
            "Image": "docker:cli",
            "WorkingDir": "/repo",
            "Cmd": ["sh", "-c", f"docker compose -p {proj_name} up -d --build >> /logs/update.log 2>&1 && echo '[4/4] === UPDATE COMPLETE ===' >> /logs/update.log || echo '[ERROR] Rebuild failed' >> /logs/update.log"],
            "HostConfig": {
                "AutoRemove": True,
                "Binds": ["/var/run/docker.sock:/var/run/docker.sock", f"{host_repo}:/repo", f"{SYSTEM_DIR}/logs:/logs"],
            },
        })
        created = json.loads(docker_sock("POST", "/containers/create?name=ripper-updater", timeout=15, body=create_payload))
        cid = created.get("Id")
        if not cid:
            raise RuntimeError(f"Failed to create updater container: {created}")
        docker_sock("POST", f"/containers/{cid}/start")
        return True, "Rebuilding containers in background..."
    except Exception as e:
        with open(log_path, "a") as lf:
            lf.write(f"[ERROR] {e}\n")
        return False, str(e)


def apply_makemkv_min_rip(min_rip_mins):
    try:
        mins = max(1, int(float(min_rip_mins or 10)))
    except Exception:
        mins = 10
    secs = str(mins * 60)
    env_path = "/repo/.env"
    lines = []
    if os.path.exists(env_path):
        with open(env_path, encoding="utf-8", errors="ignore") as f:
            lines = [l for l in f.readlines() if not l.startswith("MIN_RIP_SECONDS=")]
    lines.append(f"MIN_RIP_SECONDS={secs}\n")
    with open(env_path, "w", encoding="utf-8") as f:
        f.writelines(lines)

    raw = docker_sock("GET", f"/containers/{_resolve_container('makemkv')}/json")
    if "Config" not in raw:
        return
    cur_env = json.loads(raw).get("Config", {}).get("Env", [])
    if f"AUTO_DISC_RIPPER_MIN_TITLE_LENGTH={secs}" in cur_env:
        return

    info = json.loads(docker_sock("GET", "/containers/ripper-ui/json"))
    host_repo = next((m["Source"] for m in info.get("Mounts", []) if m.get("Destination") == "/repo"), "")
    proj_name = info.get("Config", {}).get("Labels", {}).get("com.docker.compose.project", "blinkys-auto-dvd-ripper")
    if not host_repo:
        return
    docker_sock("DELETE", "/containers/ripper-makemkv-reconfig?force=true")
    payload = json.dumps({
        "Image": "docker:cli",
        "WorkingDir": "/repo",
        "Cmd": ["sh", "-c", f"docker compose -p {proj_name} up -d --no-deps makemkv"],
        "HostConfig": {
            "AutoRemove": True,
            "Binds": ["/var/run/docker.sock:/var/run/docker.sock", f"{host_repo}:/repo"],
        },
    })
    created = json.loads(docker_sock("POST", "/containers/create?name=ripper-makemkv-reconfig", timeout=15, body=payload))
    if created.get("Id"):
        docker_sock("POST", f"/containers/{created['Id']}/start")


def apply_handbrake_bypass(skip):
    sys_dir = os.environ.get("SYSTEM_DIR", "/data/system")
    hook_dir = os.path.join(sys_dir, "makemkv", "hooks")
    os.makedirs(hook_dir, exist_ok=True)
    hook_path = os.path.join(hook_dir, "disc_rip_terminated.sh")
    hook_script = """#!/bin/sh
CONF="/sysdata/config/organizer.conf"
LOG="/sysdata/logs/rename_history.log"
SKIP=$(grep -E '^SKIP_HANDBRAKE=' "$CONF" 2>/dev/null | tail -n1 | cut -d'=' -f2 | tr -d '"' | tr -d "'" | tr -d ' ')
[ "$SKIP" = "true" ] || exit 0
mkdir -p /storage/to_organize /sysdata/logs
TS=$(date '+%Y-%m-%d %H:%M:%S')
for DIR in /storage/raw/*; do
    [ -d "$DIR" ] || continue
    DISC=$(basename "$DIR")
    for F in "$DIR"/*.mkv "$DIR"/*.mp4 "$DIR"/*.m4v; do
        [ -f "$F" ] || continue
        FN=$(basename "$F")
        DEST="/storage/to_organize/${DISC} - ${FN}"
        mv "$F" "$DEST" && echo "[$TS] [REMUX_BYPASS] raw/${DISC}/${FN} -> to_organize/${DISC} - ${FN} (MakeMKV hook)" >> "$LOG"
    done
    rmdir "$DIR" 2>/dev/null || true
done
wget -qO- --post-data="" http://ripper-ui:8090/api/organize >/dev/null 2>&1 &
"""
    with open(hook_path, "w", encoding="utf-8") as f:
        f.write(hook_script)
    os.chmod(hook_path, 0o755)
    alt_path = os.path.join(hook_dir, "gui_disc_rip_terminated.sh")
    with open(alt_path, "w", encoding="utf-8") as f:
        f.write(hook_script)
    os.chmod(alt_path, 0o755)

    raw = docker_sock("GET", "/containers/handbrake/json")
    if "State" in raw and not json.loads(raw).get("State", {}).get("Running", False):
        docker_sock("POST", "/containers/handbrake/start", timeout=20)
