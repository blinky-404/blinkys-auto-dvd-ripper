#!/usr/bin/env python3
"""Blinky's Auto DVD Ripper v2.4.1 — Modular Media Organizer Coordinator."""
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from platform_utils import (
    MEDIA_DIR, ensure_dirs, load_conf, log,
    current_cpu_pct, single_instance_lock,
)
from media_probe import audit_audio_streams, probe_media, evaluate_quality
from metadata_lookup import resolve_source_title, extract_search_query
from voting_engine import resolve_title_consensus
from file_router import quarantine_silent_and_rescue_raw, route_media_file, promote_raw_remuxes
from tv_organizer import route_tv_batch


def process_finished():
    ensure_dirs()
    cfg = load_conf()
    max_lines = int(cfg.get("LOG_MAX_LINES", 500))
    if cfg.get("SKIP_HANDBRAKE", "false") == "true":
        promote_raw_remuxes()
    fin_dir = os.path.join(MEDIA_DIR, "to_organize")
    exts = (".mp4", ".mkv", ".m4v")
    files = [
        os.path.join(r, fn)
        for r, _, fns in os.walk(fin_dir)
        if "/." not in r
        for fn in fns
        if fn.lower().endswith(exts) and not fn.startswith(".")
    ]
    if not files:
        log("Organizer check complete: No new files in to_organize/.", max_lines)
        return

    is_tv_mode = cfg.get("DISC_MODE", "movie").lower() == "tv"
    tv_batch = []
    for fpath in sorted(files):
        if time.time() - os.path.getmtime(fpath) < 20:
            continue
        fname = os.path.basename(fpath)
        stem, _ = os.path.splitext(fname)
        if cfg.get("SKIP_HANDBRAKE", "false") != "true":
            audit_audio_streams(fpath, fname)

        if "_AI_HOLD" in stem and current_cpu_pct() >= 55.0:
            continue

        log(f"Processing: {fname}", max_lines)
        info = probe_media(fpath)
        if not info:
            log(f"   -> ERROR: Could not read streams for {fname}; skipping.", max_lines)
            continue

        if not info["a_codecs"] and cfg.get("ENABLE_SILENT_QUARANTINE") == "true":
            quarantine_silent_and_rescue_raw(fpath, fname)
            continue

        file_is_tv = True if fname.startswith("[tv]") else (False if fname.startswith("[movie]") else is_tv_mode)
        if file_is_tv:
            tv_batch.append({"fpath": fpath, "fname": fname, "info": info})
            continue
        is_short, is_low, _ = evaluate_quality(info, cfg)
        raw_title = resolve_source_title(fpath, fname)
        query = extract_search_query(raw_title)

        title, _, held, tmp_snap = resolve_title_consensus(
            fpath, fname, info, query, cfg
        )
        if held or not title:
            continue

        route_media_file(fpath, fname, title, info, is_short, is_low, tmp_snap, cfg)


    if tv_batch:
        route_tv_batch(tv_batch, cfg)

if __name__ == "__main__":
    with single_instance_lock() as acquired:
        if not acquired:
            sys.exit(0)
        process_finished()

