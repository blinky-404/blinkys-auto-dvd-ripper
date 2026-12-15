"""Local Ollama & Google Gemini Vision/Text identification and disc-label cleanup."""
import os
import re
import json
import time
import base64
import subprocess
import urllib.request
from platform_utils import SYSTEM_DIR, log
from metadata_lookup import clean_disc_name

OLLAMA_HOST = "http:" + "//127.0.0.1:11434"
GEMINI_BASE = (
    "https:" + "//https://googleapis.com"
    + "/v1beta/models/gemini-2.0-flash:generateContent?key="
)


def pick_secondary_ollama_model(primary_model, cfg):
    chosen = cfg.get("SECONDARY_AI_MODEL", "moondream").strip()
    if not chosen or chosen.lower() == "none" or chosen == primary_model:
        return None
    mdir = os.path.join(
        SYSTEM_DIR, "ollama/models/manifests/registry.ollama.ai/library"
    )
    if not os.path.isdir(mdir):
        return None
    base = chosen.split(":")[0]
    return chosen if base in os.listdir(mdir) else None


def build_vision_prompt(video_path, custom_p=""):
    base_name = os.path.basename(video_path)
    raw_stem, _ = os.path.splitext(base_name)
    if " - " in raw_stem:
        raw_stem, _ = raw_stem.split(" - ", 1)
    hint = re.sub(
        r"(_AI_HOLD|_SHORT_\d+m|\s*\(Unmatched\)|\b(USA|DES|4X3|WS|FS|PS|AC|DC)\b|"
        r"[-_\s]*\b[A-Z]\d+\b|[-_\s]*[tT]\d+$)",
        "",
        clean_disc_name(raw_stem),
        flags=re.I,
    )
    hint = re.sub(r"\s+", " ", hint).strip()
    junk = {
        "dvd video", "disc 1", "disc 2", "video ts", "movie",
        "video", "disc", "dvd", "main", "unknown", "unidentified",
        "untitled", "title00", "title01",
    }
    if len(hint) <= 2 or hint.lower() in junk:
        hint = ""
    prompt = custom_p.strip() if custom_p.strip() else (
        "Identify the exact movie, TV show, or concert title shown "
        "in these video frames (check any title cards, credits, "
        "actors, or logos). Reply ONLY with the clean title (and "
        "year if known). If completely unrecognizable, reply UNKNOWN."
    )
    if hint:
        prompt += (
            f" Filename/disc label clue (may be abbreviated or "
            f"unrelated-verify against what you actually see in the "
            f"frames): '{hint}'."
        )
    return prompt

def identify_with_ai(video_path, duration_secs, out_dir, cfg, model_name=None):
    provider = cfg.get("AI_PROVIDER", "none")
    if provider == "none":
        return None
    os.makedirs(out_dir, exist_ok=True)
    batches = [
        [0.02, 0.05, 0.10, 0.18],
        [0.01, 0.03, 0.07, 0.12, 0.25, 0.35],
        [0.42, 0.50, 0.58, 0.66, 0.74, 0.82],
        [0.88, 0.91, 0.93, 0.95, 0.97, 0.99],
        [0.015, 0.04, 0.15, 0.30, 0.70, 0.94],
    ]
    prompt = build_vision_prompt(video_path, cfg.get("AI_PROMPT_VISION", ""))
    obin = os.path.join(SYSTEM_DIR, "ollama/bin/ollama")
    model = model_name or cfg.get("LOCAL_AI_MODEL", "gemma3:4b")
    env = dict(
        os.environ,
        OLLAMA_MODELS=os.path.join(SYSTEM_DIR, "ollama/models"),
        OLLAMA_HOST="127.0.0.1:11434",
    )
    srv = None
    if provider == "local_ollama" and os.path.exists(obin):
        srv = subprocess.Popen(
            [obin, "serve"], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(15):
            try:
                urllib.request.urlopen(f"{OLLAMA_HOST}/", timeout=1)
                break
            except Exception:
                time.sleep(0.5)
    try:
        total_snaps = 0
        for b_idx, pcts in enumerate(batches):
            frames = []
            for idx, pct in enumerate(pcts):
                ts = max(2, int(duration_secs * pct))
                f_out = os.path.join(out_dir, f"_frame_{b_idx}_{idx}.jpg")
                subprocess.run(
                    ["ffmpeg", "-y", "-ss", str(ts), "-i", video_path, "-vframes", "1", "-q:v", "4", f_out],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                if os.path.exists(f_out):
                    frames.append(f_out)
            if not frames:
                return None
            total_snaps += len(frames)
            cols = 2 if len(frames) <= 4 else 3
            rows = (len(frames) + cols - 1) // cols
            grid_path = os.path.join(out_dir, "preview_grid.jpg")
            subprocess.run(
                [
                    "ffmpeg", "-y", "-pattern_type", "glob",
                    "-i", os.path.join(out_dir, f"_frame_{b_idx}_*.jpg"),
                    "-filter_complex", f"scale=480:-1,tile={cols}x{rows}",
                    grid_path,
                ],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            for f in frames:
                try:
                    os.remove(f)
                except OSError:
                    pass
            if not os.path.exists(grid_path):
                return None

            ans = ""
            if provider == "local_ollama":
                with open(grid_path, "rb") as gf:
                    b64_img = base64.b64encode(gf.read()).decode()
                payload = json.dumps({
                    "model": model, "prompt": prompt, "images": [b64_img],
                    "stream": False, "keep_alive": "5m",
                    "options": {"num_predict": 32, "temperature": 0.1},
                }).encode()
                req = urllib.request.Request(
                    f"{OLLAMA_HOST}/api/generate", data=payload,
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=300) as resp:
                    ans = json.loads(resp.read().decode()).get("response", "").strip()
            elif provider == "gemini" and cfg.get("GEMINI_API_KEY"):
                with open(grid_path, "rb") as gf:
                    b64_img = base64.b64encode(gf.read()).decode()
                body = json.dumps({
                    "contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": "image/jpeg", "data": b64_img}}]}]
                }).encode()
                req = urllib.request.Request(
                    f"{GEMINI_BASE}{cfg['GEMINI_API_KEY']}", data=body,
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read().decode())
                    cand = data.get("candidates", [{}])[0]
                    part = cand.get("content", {}).get("parts", [{}])[0]
                    ans = part.get("text", "").strip()

            clean_ans = re.sub(r'[\\/:*?"<>|]', "", ans).strip()
            bad_words = ("UNKNOWN", "UNIDENTIFIED", "NOT SURE", "CANNOT IDENTIFY", "SORRY")
            if clean_ans and not any(b in clean_ans.upper() for b in bad_words):
                log(f"   -> AI Vision ({model}) guessed '{clean_ans}' after {total_snaps} snapshots")
                os.remove(grid_path)
                return clean_ans
            log(f"   -> AI Vision ({model}) pass {b_idx+1}/{len(batches)} ({total_snaps}/30 snapshots) inconclusive")
    except Exception as ex:
        log(f"   -> AI Vision error: {ex}")
    finally:
        if srv:
            srv.terminate()
            srv.wait(timeout=5)
    return None


def normalize_disc_label_with_ai(raw_label, cfg):
    provider = cfg.get("AI_PROVIDER", "none")
    if provider == "none" or not raw_label:
        return None
    cleaned = clean_disc_name(raw_label)
    cleaned = re.sub(r"\(\s*Unmatched\s*\)", "", cleaned, flags=re.I)
    cleaned = re.sub(
        r"(\bAI\s*HOLD\b|\bSHORT\s*\d+m\b|\b(USA|DES|4X3|WS|FS|PS|AC|DC)\b|"
        r"[-_\s]*\b[A-Z]\d+\b|[-_\s]*[tT]\d+$)",
        "",
        cleaned,
        flags=re.I,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) <= 2:
        return None
    clp = cfg.get("AI_PROMPT_LABEL_CLEANUP", "").strip()
    prompt = f"{clp} Disc label: '{cleaned}'" if clp else (
        "Clean up this DVD or Blu-ray disc label into a properly spaced, correctly spelled "
        "movie or TV title. If a standalone 'N' connects two words, expand it to 'and'. "
        "Separate glued words and fix spelling typos, but NEVER replace the title with a "
        "different movie. Reply ONLY with the cleaned title (no quotes or extra text). "
        f"Disc label: '{cleaned}'"
    )
    obin = os.path.join(SYSTEM_DIR, "ollama/bin/ollama")
    model = cfg.get("LOCAL_AI_MODEL", "gemma3:4b").strip()
    env = dict(
        os.environ,
        OLLAMA_MODELS=os.path.join(SYSTEM_DIR, "ollama/models"),
        OLLAMA_HOST="127.0.0.1:11434",
    )
    srv = None
    try:
        if provider == "local_ollama" and os.path.exists(obin):
            srv = subprocess.Popen(
                [obin, "serve"], env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            for _ in range(15):
                try:
                    urllib.request.urlopen(f"{OLLAMA_HOST}/", timeout=1)
                    break
                except Exception:
                    time.sleep(0.5)
            payload = json.dumps({
                "model": model, "prompt": prompt, "stream": False,
                "keep_alive": "2m", "options": {"num_predict": 24, "temperature": 0.0},
            }).encode()
            req = urllib.request.Request(
                f"{OLLAMA_HOST}/api/generate", data=payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                ans = json.loads(resp.read().decode()).get("response", "").strip()
        elif provider == "gemini" and cfg.get("GEMINI_API_KEY"):
            body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode()
            req = urllib.request.Request(
                f"{GEMINI_BASE}{cfg['GEMINI_API_KEY']}", data=body,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode())
                cand = (data.get("candidates") or [{}])
                part = (cand.get("content", {}).get("parts") or [{}])
                ans = part.get("text", "").strip()
        else:
            return None

        fixed = re.sub(r'[\\/:*?"<>|\'"]', "", ans).strip()
        if "_" in fixed or (any(c.isdigit() for c in fixed) and not any(c.isdigit() for c in cleaned)):
            return cleaned
        stopwords = {"a", "an", "and", "the", "of", "in", "on", "to", "for", "or", "at", "by"}
        if fixed and fixed.lower() not in stopwords and len(fixed) >= max(3, int(len(cleaned) * 0.5)) and fixed.lower() != cleaned.lower() and len(fixed) <= 80:
            log(f"   -> AI label typo cleanup: '{cleaned}' -> '{fixed}'")
            return fixed
    except Exception as ex:
        log(f"   -> AI label cleanup skipped: {ex}")
    finally:
        if srv:
            srv.terminate()
            srv.wait(timeout=5)
    return None
