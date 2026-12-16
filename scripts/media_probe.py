"""FFprobe duration/resolution inspection and audio stream audit/rescue."""
import os
import json
import subprocess
from datetime import datetime
from platform_utils import AUDIO_LOG


def audit_audio_streams(filepath, fname):
    try:
        cmd = [
            "ffprobe", "-v", "error", "-select_streams", "a",
            "-show_entries",
            "stream=index,codec_name,channels:stream_tags=language",
            "-of", "csv=p=0", filepath,
        ]
        ap = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        tracks = " | ".join(
            [x.strip() for x in ap.stdout.strip().splitlines() if x.strip()]
        ) or "NONE (0 audio tracks)"
        os.makedirs(os.path.dirname(AUDIO_LOG), exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(AUDIO_LOG, "a", encoding="utf-8") as af:
            af.write(f"[{ts}] {fname} -> Audio Streams: {tracks}\n")
    except Exception:
        pass


def probe_media(filepath):
    cmd = [
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", filepath,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return None
    data = json.loads(res.stdout)
    fmt = data.get("format", {})
    dur = float(fmt.get("duration", 0))
    br = int(fmt.get("bit_rate", 0)) // 1000
    streams = data.get("streams", [])
    vs = next((s for s in streams if s.get("codec_type") == "video"), None)
    aus = [s for s in streams if s.get("codec_type") == "audio"]
    if not vs:
        return None
    return {
        "duration_mins": round(dur / 60.0, 1),
        "duration_secs": dur,
        "bitrate_kbps": br,
        "width": int(vs.get("width", 0)),
        "height": int(vs.get("height", 0)),
        "v_codec": vs.get("codec_name", "unknown"),
        "a_codecs": [
            f"{s.get('codec_name')}({s.get('channels')}ch)" for s in aus
        ],
    }


def evaluate_quality(info, cfg):
    min_mins = float(cfg.get("MIN_RUNTIME_MINS") or 45)
    is_short = (
        cfg.get("ENABLE_RUNTIME_CHECK") == "true"
        and info["duration_mins"] < min_mins
    )
    is_low = False
    reasons = []
    if cfg.get("ENABLE_QUALITY_SORT") == "true":
        min_h = int(cfg.get("MIN_VIDEO_HEIGHT") or 300)
        min_br = int(cfg.get("MIN_VIDEO_BITRATE_KBPS") or 400)
        if info["height"] < min_h:
            is_low = True
            reasons.append(f"Height {info['height']}p")
        if 0 < info["bitrate_kbps"] < min_br:
            is_low = True
            reasons.append(f"Bitrate {info['bitrate_kbps']}kbps")
    return is_short, is_low, reasons
