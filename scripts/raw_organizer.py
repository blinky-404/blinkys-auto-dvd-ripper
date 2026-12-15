#!/usr/bin/env python3
import os, re, shutil, time
from platform_utils import MEDIA_DIR, load_conf, log, log_rename_event
from media_probe import probe_media
from metadata_lookup import extract_search_query, is_generic_name
from tv_organizer import lookup_tmdb_tv_season, _safe_name, _move_no_overwrite

def _ai_clean_tv_label(raw_title, cfg):
    clean_lbl = re.sub(r"[_.-]+", " ", str(raw_title or "")).strip()
    m_s = re.search(r"(?:SEASON\s*|\bS)(\d{1,2})(?:\b|D\d|E\d|_)", clean_lbl, re.I)
    det_s = int(m_s.group(1)) if m_s and 1 <= int(m_s.group(1)) <= 99 else None
    stripped = re.sub(r"\b(SEASON|DISC|DISK|DVD|VOLUME|VOL|PART|PT)\s*\d{1,2}\b|\bS\d{1,2}(?:E\d{1,3}|D\d{1,2})?\b", " ", clean_lbl, flags=re.I)
    q = extract_search_query(stripped) or extract_search_query(clean_lbl)
    if cfg.get("AI_PROVIDER", "none") != "none" and not is_generic_name(clean_lbl):
        try:
            from ai_vision import normalize_disc_label_with_ai
            ai_q = normalize_disc_label_with_ai(clean_lbl, cfg)
            if ai_q and len(re.sub(r"[^A-Za-z]", "", ai_q)) >= 2:
                q = re.sub(r"\b(SEASON|S)\s*\d{1,2}\b", "", ai_q, flags=re.I).strip() or q
        except Exception:
            pass
    return (q or "").strip(), det_s

def _makemkv_active():
    for pid in os.listdir("/proc"):
        if pid.isdigit() and os.path.exists(f"/proc/{pid}/comm"):
            try:
                with open(f"/proc/{pid}/comm") as cf:
                    if cf.read().strip() == "makemkvcon":
                        return True
            except Exception:
                pass
    return False

def _detect_disc_num(raw_dir_name, season_raw_dir, season_fin_dir):
    m = re.search(r"(?:DISC|DISK|D)[_\s-]*(\d{1,2})\b", raw_dir_name, re.I)
    if m:
        return int(m.group(1))
    seen_discs = set()
    for d in (season_raw_dir, season_fin_dir):
        if os.path.isdir(d):
            for fn in os.listdir(d):
                md = re.search(r"S\d{1,2}D(\d{1,2})", fn, re.I)
                if md:
                    seen_discs.add(int(md.group(1)))
    if seen_discs:
        return max(seen_discs) + 1
    if os.path.isdir(season_fin_dir):
        eps = [f for f in os.listdir(season_fin_dir) if f.lower().endswith((".mp4", ".mkv"))]
        if eps:
            return (len(eps) // 4) + 1
    return 1

def organize_raw_discs(cfg=None):
    cfg = cfg or load_conf()
    if cfg.get("DISC_MODE", "movie").lower() != "tv":
        return False
    raw_root = os.path.join(MEDIA_DIR, "raw")
    if not os.path.isdir(raw_root):
        return False
    max_lines = int(cfg.get("LOG_MAX_LINES", 500))
    token = cfg.get("TMDB_TOKEN", "").strip() or cfg.get("TMDB_API_KEY", "").strip()
    hint_show = cfg.get("TV_SHOW_NAME", "").strip()
    hint_season = max(1, int(cfg.get("TV_SEASON", "1") or 1))
    moved_any = False

    for entry in sorted(os.listdir(raw_root)):
        sub = os.path.join(raw_root, entry)
        if not os.path.isdir(sub) or entry.startswith("."):
            continue
        mkvs = sorted(f for f in os.listdir(sub) if f.lower().endswith(".mkv") and not f.startswith("."))
        if not mkvs:
            continue
        newest_age = min(time.time() - os.path.getmtime(os.path.join(sub, f)) for f in mkvs)
        if newest_age < 6 or (cfg.get("SKIP_PIPELINE_HOLD") != "true" and _makemkv_active()):
            continue

        base_lbl = re.sub(r"(?<=[A-Za-z0-9])-[A-Za-z0-9]{6}(?=\s|-|_|$)", "", entry).strip()
        if is_generic_name(base_lbl):
            if hint_show:
                query, det_s = hint_show, hint_season
            else:
                from metadata_lookup import resolve_source_title
                from voting_engine import resolve_title_consensus
                f0 = os.path.join(sub, mkvs[0])
                info0 = probe_media(f0) or {"duration_mins": 25.0}
                t_ai, _, held, _ = resolve_title_consensus(f0, mkvs[0], info0, "", cfg)
                if held or not t_ai:
                    continue
                query, det_s = re.sub(r"\s*\(\d{4}\)", "", t_ai).strip(), 1
        else:
            query, lbl_s = _ai_clean_tv_label(base_lbl, cfg)
            det_s = lbl_s or 1

        meta = lookup_tmdb_tv_season(query, det_s, token) if query else None
        show_label = meta["show_label"] if meta else _safe_name((query or "Unknown Show").title())
        avg_rt = meta["avg_runtime"] if (meta and meta.get("avg_runtime", 0) > 0) else 0.0

        season_raw = os.path.join(raw_root, show_label, f"Season {det_s:02d}")
        season_fin = os.path.join(MEDIA_DIR, "finished", show_label, f"Season {det_s:02d}")
        disc_num = _detect_disc_num(base_lbl, season_raw, season_fin)
        os.makedirs(season_raw, exist_ok=True)

        for idx, fn in enumerate(mkvs):
            src_f = os.path.join(sub, fn)
            info = probe_media(src_f) or {}
            dur = float(info.get("duration_mins") or 0.0)
            m_t = re.search(r"_t(\d+)", fn, re.I)
            trk = int(m_t.group(1)) if m_t else idx
            if avg_rt > 0 and dur > avg_rt * 1.35 and not (avg_rt * 1.65 <= dur <= avg_rt * 2.25):
                q_dir = os.path.join(MEDIA_DIR, "quarantine", "tv_review", show_label)
                saved = _move_no_overwrite(src_f, q_dir, f"{show_label} - S{det_s:02d}D{disc_num:02d} - PlayAll_Review ({dur:.0f}m).mkv")
                log_rename_event("RAW_TV_QUARANTINE", fn, f"quarantine/tv_review/{show_label}/{saved}", "Pre-HandBrake Play-All filter")
                log(f"   -> Raw Pre-Filter: Quarantined oversized Play-All ({dur:.1f}m) before HandBrake: {saved}", max_lines)
                moved_any = True
                continue
            out_mkv = f"{show_label} - S{det_s:02d}D{disc_num:02d}_t{trk:02d}.mkv"
            saved = _move_no_overwrite(src_f, season_raw, out_mkv)
            log(f"   -> Raw Pre-Label: raw/{show_label}/Season {det_s:02d}/{saved}", max_lines)
            moved_any = True

        try:
            if not os.listdir(sub):
                os.rmdir(sub)
        except Exception:
            pass
    return moved_any
