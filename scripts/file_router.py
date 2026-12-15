"""Movie file routing, quality/short-clip quarantines, and no-overwrite renaming."""
import time
import os
import re
import shutil
from platform_utils import MEDIA_DIR, log, log_rename_event


def _split_disc_stem(stem):
    if " - " in stem:
        left, right = stem.split(" - ", 1)
        return left.strip(), right.strip()
    return "", stem


def quarantine_silent_and_rescue_raw(fpath, fname):
    stem, ext = os.path.splitext(fname)
    dest = os.path.join(MEDIA_DIR, "quarantine", "no_audio", f"{stem}_NO_AUDIO{ext}")
    shutil.move(fpath, dest)
    log_rename_event("QUARANTINE_NO_AUDIO", fname, f"quarantine/no_audio/{os.path.basename(dest)}")
    log("   -> QUARANTINED to quarantine/no_audio/ (0 audio tracks)")
    disc_prefix, raw_stem = _split_disc_stem(stem)
    raw_base = os.path.join(MEDIA_DIR, "raw")
    for r_root, _, r_files in os.walk(raw_base, topdown=False):
        if r_root == raw_base:
            continue
        if disc_prefix and os.path.basename(r_root) != disc_prefix:
            continue
        for cand in (f"{stem}.mkv", f"{raw_stem}.mkv"):
            if cand in r_files:
                c_stem = os.path.splitext(cand)[0]
                dest_ap = os.path.join(
                    MEDIA_DIR, "quarantine", "audio_problems",
                    f"{c_stem}_AUDIO_PROBLEM.mkv",
                )
                shutil.move(os.path.join(r_root, cand), dest_ap)
                log_rename_event("RAW_RESCUE", f"raw/{os.path.basename(r_root)}/{cand}", f"quarantine/audio_problems/{os.path.basename(dest_ap)}")
                log(f"   -> Rescued raw MKV to quarantine/audio_problems/{os.path.basename(dest_ap)}")
        if not os.listdir(r_root):
            os.rmdir(r_root)


def cleanup_raw_source(stem):
    disc_prefix, raw_stem = _split_disc_stem(stem)
    raw_base = os.path.join(MEDIA_DIR, "raw")
    for r_root, _, r_files in os.walk(raw_base, topdown=False):
        if r_root == raw_base:
            continue
        if disc_prefix and os.path.basename(r_root) != disc_prefix:
            continue
        for cand in (f"{stem}.mkv", f"{raw_stem}.mkv"):
            if cand in r_files:
                os.remove(os.path.join(r_root, cand))
                log(f"   -> Deleted source MKV: {os.path.basename(r_root)}/{cand}")
        if not os.listdir(r_root):
            os.rmdir(r_root)
            log(f"   -> Removed empty raw folder: {os.path.basename(r_root)}/")


def route_media_file(fpath, fname, title, info, is_short, is_low, tmp_snap, cfg):
    stem, ext = os.path.splitext(fname)
    safe = re.sub(r'[\\/:*?"<>|]', "", title).strip()
    base_bucket = (
        "short_videos"
        if is_short
        else ("quarantine/low_quality" if is_low else "finished")
    )
    dest_dir = os.path.join(MEDIA_DIR, base_bucket, safe)
    os.makedirs(dest_dir, exist_ok=True)
    out_name = (
        f"{safe} - Extra ({info['duration_mins']}m){ext}"
        if is_short
        else f"{safe}{ext}"
    )
    final_dest = os.path.join(dest_dir, out_name)
    if os.path.exists(final_dest):
        b_name, b_ext = os.path.splitext(out_name)
        dup_n = 2
        while os.path.exists(os.path.join(dest_dir, f"{b_name} ({dup_n}){b_ext}")):
            dup_n += 1
        out_name = f"{b_name} ({dup_n}){b_ext}"
        final_dest = os.path.join(dest_dir, out_name)
    shutil.move(fpath, final_dest)
    hist_entry = log_rename_event("ORGANIZED", fname, f"{base_bucket}/{safe}/{out_name}")
    cleanup_raw_source(stem)

    if tmp_snap and os.path.exists(tmp_snap):
        shutil.move(tmp_snap, os.path.join(dest_dir, f"{safe}_AI_preview.jpg"))
        log(f"   -> Saved AI snapshot grid for review: {safe}_AI_preview.jpg")

    if cfg.get("SAVE_MOVIE_INFO_TXT", "true") == "true":
        quality_str = "LOW QUALITY" if is_low else "FULL QUALITY"
        audio_str = ", ".join(info["a_codecs"]) or "NONE"
        info_txt = (
            f"Title: {safe}\n"
            f"Source: {fname}\n"
            f"Status: {quality_str}\n"
            f"Resolution: {info['width']}x{info['height']} ({info['v_codec']})\n"
            f"Bitrate: {info['bitrate_kbps']} kbps\n"
            f"Runtime: {info['duration_mins']} mins\n"
            f"Audio: {audio_str}\n"
            f"History: {hist_entry}\n"
        )
        with open(os.path.join(dest_dir, f"{safe}_info.txt"), "w", encoding="utf-8") as tf:
            tf.write(info_txt)

    log(f"   -> Routed to {base_bucket}/{safe}/")



def promote_raw_remuxes():
    raw_base = os.path.join(MEDIA_DIR, "raw")
    fin_dir = os.path.join(MEDIA_DIR, "to_organize")
    os.makedirs(fin_dir, exist_ok=True)
    moved = 0
    if not os.path.isdir(raw_base):
        return moved
    now = time.time()
    for r_root, _, r_files in sorted(os.walk(raw_base, topdown=False)):
        for fn in sorted(r_files):
            if not fn.lower().endswith((".mkv", ".mp4", ".m4v")) or fn.startswith("."):
                continue
            src = os.path.join(r_root, fn)
            try:
                if now - os.path.getmtime(src) < 30:
                    continue
            except OSError:
                continue
            disc = os.path.basename(r_root) if r_root != raw_base else ""
            out_name = f"{disc} - {fn}" if disc and not fn.startswith(f"{disc} - ") else fn
            dst = os.path.join(fin_dir, out_name)
            shutil.move(src, dst)
            rel_src = f"raw/{disc}/{fn}" if disc else f"raw/{fn}"
            log_rename_event("REMUX_BYPASS", rel_src, f"to_organize/{out_name}", "HandBrake bypassed")
            log(f"   -> Remux bypass: {rel_src} -> to_organize/{out_name}")
            moved += 1
        if r_root != raw_base:
            try:
                if not os.listdir(r_root):
                    os.rmdir(r_root)
            except OSError:
                pass
    return moved
