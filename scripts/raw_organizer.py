#!/usr/bin/env python3
"""Pre-HandBrake TV raw season organizer, MKV title reader, and Play-All filter."""
import os, re, subprocess, time
from platform_utils import MEDIA_DIR, SYSTEM_DIR, load_conf, log, log_rename_event
from media_probe import probe_media
from metadata_lookup import extract_search_query, is_generic_name
from tv_organizer import lookup_tmdb_tv_season, _safe_name, _move_no_overwrite

def _makemkv_active():
    try:
        r = subprocess.run(["docker", "top", "makemkv"], capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and "makemkvcon" in (r.stdout or ""):
            return True
    except Exception:
        pass
    return False

def _ai_extract_tv_title(label, cfg, hint_show=""):
    clean_lbl = re.sub(r"[_.-]+", " ", str(label or "")).strip()
    m_s = re.search(r"(?:SEASON\s*|\bS)(\d{1,2})(?:\b|D\d|E\d|_)", clean_lbl, re.I)
    det_s = int(m_s.group(1)) if m_s and 1 <= int(m_s.group(1)) <= 99 else None
    q = extract_search_query(re.sub(r"\b(SEASON|DISC|DISK|DVD|VOLUME|VOL)\s*\d{1,2}\b|\bS\d{1,2}(?:E\d{1,3}|D\d{1,2})?\b", " ", clean_lbl, flags=re.I)) or clean_lbl
    if cfg.get("AI_PROVIDER", "none") != "none" and cfg.get("IDENTIFY_MODE", "db_then_ai") != "db_only" and not is_generic_name(clean_lbl):
        from metadata_lookup import _pick_text_ollama_model, _ollama_text_prompt
        obin = os.path.join(SYSTEM_DIR, "ollama/bin/ollama")
        model = _pick_text_ollama_model(obin, cfg)
        if os.path.exists(obin) and model and not any(v in model.lower() for v in ("moondream", "llava", "bakllava")):
            custom_p = cfg.get("AI_PROMPT_LABEL_CLEANUP", "").strip()
            hint_clause = (
                f" The user suggested '{hint_show}' — use that if it plausibly matches the disc label or is an abbreviation/unspaced form of it, otherwise ignore the suggestion and identify the actual disc."
                if hint_show else ""
            )
            prompt = (
                f"{custom_p}{hint_clause} TV DVD label: '{clean_lbl}'" if custom_p else
                "Identify the official TV series or franchise name from this DVD label. "
                "Expand abbreviations and split merged words (e.g. '3STOOGES SCN' -> 'The Three Stooges', 'BURNNOTICE_S1_D1' -> 'Burn Notice') and omit season, disc, volume, or studio tags."
                f"{hint_clause} Reply ONLY with the official show name. Label: '{clean_lbl}'"
            )
            raw_ans = _ollama_text_prompt(obin, model, prompt, timeout=45)
            ans = re.sub(r'^["\']+|["\']+$', "", raw_ans.splitlines()[0] if raw_ans else "").strip()
            if ans and ans.upper() != "UNKNOWN" and len(re.sub(r"[^A-Za-z]", "", ans)) >= 2 and len(ans) < 80:
                q = ans
    return (q or "").strip(), det_s

def _detect_disc_num(label_text, season_raw_dir, season_fin_dir):
    m = re.search(r"(?:DISC|DISK|S\d{1,2}D|D)[_\s-]*(\d{1,2})\b", label_text, re.I)
    if m:
        return int(m.group(1))
    seen = set()
    for d in (season_raw_dir, season_fin_dir):
        if os.path.isdir(d):
            for fn in os.listdir(d):
                md = re.search(r"S\d{1,2}D(\d{1,2})", fn, re.I)
                if md:
                    seen.add(int(md.group(1)))
    return (max(seen) + 1) if seen else 1

def stamp_raw_disc_modes(cfg=None):
    cfg = cfg or load_conf()
    cleanup_stale_raw(int(cfg.get("LOG_MAX_LINES") or 500))
    mode = "tv" if cfg.get("DISC_MODE", "movie").lower() == "tv" else "movie"
    raw_root = os.path.join(MEDIA_DIR, "raw")
    if not os.path.isdir(raw_root):
        return
    for entry in os.listdir(raw_root):
        sub = os.path.join(raw_root, entry)
        if not os.path.isdir(sub) or entry.startswith("."):
            continue
        mf = os.path.join(sub, ".disc_mode")
        disc_mode = open(mf).read().strip().lower() if os.path.exists(mf) else mode
        if disc_mode != "tv":
            continue
        if any(os.path.isdir(os.path.join(sub, x)) for x in os.listdir(sub)):
            continue
        mf = os.path.join(sub, ".disc_mode")
        if not os.path.exists(mf):
            try:
                open(mf, "w").write(mode)
            except Exception:
                pass
        cf = os.path.join(sub, ".tv_context.json")
        if not os.path.exists(cf):
            try:
                import json as _json
                _json.dump({
                    "disc_mode": mode,
                    "hint_show": cfg.get("TV_SHOW_NAME", "").strip(),
                    "hint_season": max(1, int(cfg.get("TV_SEASON", "1") or 1)),
                }, open(cf, "w"))
            except Exception:
                pass


def cleanup_stale_raw(max_lines=500):
    raw_root = os.path.join(MEDIA_DIR, "raw")
    if not os.path.isdir(raw_root):
        return
    now = time.time()
    failed_file = os.path.join(SYSTEM_DIR, "handbrake", "failed_conversions")
    failed_paths = set()
    if os.path.exists(failed_file):
        try:
            for line in open(failed_file, encoding="utf-8", errors="ignore"):
                parts = line.strip().rsplit(None, 1)
                if len(parts) == 2:
                    rel = parts[0].strip().replace("/watch/", "", 1).lstrip("/")
                    failed_paths.add(rel)
                    failed_paths.add(os.path.basename(rel))
        except Exception:
            pass

    for root, dirs, files in os.walk(raw_root, topdown=False):
        for fn in list(files):
            if fn.startswith(".") or not fn.lower().endswith((".mkv", ".mp4", ".avi", ".m4v", ".ts", ".m2ts")):
                continue
            fp = os.path.join(root, fn)
            rel_fp = os.path.relpath(fp, raw_root)
            try:
                st = os.stat(fp)
                if now - st.st_mtime < 120:
                    continue
                if st.st_size < 1024 * 1024 or rel_fp in failed_paths or fn in failed_paths:
                    q_dir = os.path.join(MEDIA_DIR, "quarantine", "low_quality")
                    saved = _move_no_overwrite(fp, q_dir, fn)
                    log_rename_event("RAW_FAILED_QUARANTINE", fn, f"quarantine/low_quality/{saved}", "HandBrake failed or unplayable raw file")
                    log(f"   -> Raw Cleanup: Quarantined unplayable/failed rip -> quarantine/low_quality/{saved}", max_lines)
            except Exception:
                pass

        if root != raw_root:
            try:
                rem = os.listdir(root)
                has_media = any(not x.startswith(".") for x in rem)
                if not has_media:
                    newest = max((os.path.getmtime(os.path.join(root, x)) for x in rem), default=os.path.mtime(root))
                    if now - newest > 60:
                        for x in rem:
                            os.remove(os.path.join(root, x))
                        os.rmdir(root)
            except Exception:
                pass


def _match_existing_show_acronym(label):
    clean = re.sub(r"[_.-]+", " ", str(label or "")).strip()
    m = re.match(r"^([A-Za-z]{2,6})(?:\s+(?:S\d|D\d|SEASON|DISC|DISK|VOL)\b|\s*$)", clean, re.I)
    if not m:
        return None
    acro = m.group(1).upper()
    stop = {"THE", "A", "AN", "OF", "AND", "IN", "ON", "AT", "TO", "FOR"}
    candidates = []
    for base in (os.path.join(MEDIA_DIR, "finished"), os.path.join(MEDIA_DIR, "raw")):
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            if name.startswith(".") or not os.path.isdir(os.path.join(base, name)):
                continue
            base_title = re.sub(r"\s*\(\d{4}\)\s*$", "", name).strip()
            words = [w for w in re.findall(r"[A-Za-z0-9]+", base_title) if w.upper() not in stop]
            all_words = re.findall(r"[A-Za-z0-9]+", base_title)
            init1 = "".join(w[0].upper() for w in words)
            init2 = "".join(w[0].upper() for w in all_words)
            if acro in (init1, init2) and len(base_title) > len(acro) + 2:
                candidates.append(base_title)
    if candidates:
        candidates.sort(key=lambda x: os.path.getmtime(os.path.join(MEDIA_DIR, "finished", x)) if os.path.exists(os.path.join(MEDIA_DIR, "finished", x)) else 0, reverse=True)
        return candidates[0]
    return None

def organize_raw_discs(cfg=None):
    cfg = cfg or load_conf()
    default_mode = cfg.get("DISC_MODE", "movie").lower()
    raw_root = os.path.join(MEDIA_DIR, "raw")
    if not os.path.isdir(raw_root):
        return False
    max_lines = int(cfg.get("LOG_MAX_LINES") or 500)
    token = cfg.get("TMDB_TOKEN", "").strip() or cfg.get("TMDB_API_KEY", "").strip()
    hint_show = cfg.get("TV_SHOW_NAME", "").strip()
    hint_season = max(1, int(cfg.get("TV_SEASON", "1") or 1))
    moved_any = False

    for entry in sorted(os.listdir(raw_root)):
        sub = os.path.join(raw_root, entry)
        if not os.path.isdir(sub) or entry.startswith("."):
            continue
        disc_hint_show, disc_hint_season = hint_show, hint_season
        cf = os.path.join(sub, ".tv_context.json")
        if os.path.exists(cf):
            try:
                import json as _json
                _ctx = _json.load(open(cf))
                disc_hint_show = str(_ctx.get("hint_show") or "").strip()
                disc_hint_season = max(1, int(_ctx.get("hint_season") or 1))
            except Exception:
                pass
        mkvs = sorted(f for f in os.listdir(sub) if f.lower().endswith(".mkv") and not f.startswith("."))
        if not mkvs:
            continue
        newest_age = min(time.time() - os.path.getmtime(os.path.join(sub, f)) for f in mkvs)
        if newest_age < 6 or (cfg.get("SKIP_PIPELINE_HOLD") != "true" and _makemkv_active()):
            continue

        folder_lbl = re.sub(r"(?<=[A-Za-z0-9])-[A-Za-z0-9]{6}(?=\s|-|_|$)", "", entry).strip()
        file_lbl = re.sub(r"[-_\s]*[A-Z]\d+_t\d+$", "", os.path.splitext(mkvs[0])[0], flags=re.I).strip()
        has_words = len(re.findall(r"[A-Za-z]{3,}", file_lbl)) > 0 and not is_generic_name(file_lbl)
        best_lbl = file_lbl if has_words else folder_lbl

        if is_generic_name(best_lbl):
            if disc_hint_show:
                query, det_s = disc_hint_show, disc_hint_season
            else:
                from voting_engine import resolve_title_consensus
                f0 = os.path.join(sub, mkvs[0])
                info0 = probe_media(f0) or {"duration_mins": 25.0}
                t_ai, _, held, _ = resolve_title_consensus(f0, mkvs[0], info0, "", cfg)
                if held or not t_ai:
                    continue
                query, det_s = re.sub(r"\s*\(\d{4}\)", "", t_ai).strip(), 1
        else:
            acro_match = _match_existing_show_acronym(best_lbl)
            _, lbl_s = _ai_extract_tv_title(best_lbl, cfg, hint_show=acro_match or disc_hint_show)
            if acro_match:
                query = acro_match
            else:
                query, _ = _ai_extract_tv_title(best_lbl, cfg, hint_show=disc_hint_show)
            det_s = lbl_s if lbl_s is not None else (disc_hint_season if disc_hint_show else 1)

        meta = lookup_tmdb_tv_season(query, det_s, token) if query else None
        show_label = meta["show_label"] if meta else _safe_name((query or "Unknown Show").title())
        avg_rt = meta["avg_runtime"] if (meta and meta.get("avg_runtime", 0) > 0) else 0.0

        season_raw = os.path.join(raw_root, show_label, f"Season {det_s:02d}")
        season_fin = os.path.join(MEDIA_DIR, "finished", show_label, f"Season {det_s:02d}")
        locked_disc = None
        if os.path.exists(cf):
            try:
                import json as _json
                locked_disc = _json.load(open(cf)).get("disc_num")
            except Exception:
                pass
        disc_num = int(locked_disc) if locked_disc else _detect_disc_num(best_lbl, season_raw, season_fin)
        if not locked_disc:
            try:
                import json as _json
                _c = _json.load(open(cf)) if os.path.exists(cf) else {}
                _c["disc_num"] = disc_num
                _json.dump(_c, open(cf, "w"))
            except Exception:
                pass
        os.makedirs(season_raw, mode=0o777, exist_ok=True)
        try:
            os.chmod(os.path.dirname(season_raw), 0o777); os.chmod(season_raw, 0o777)
        except Exception:
            pass

        import hashlib as _hashlib
        seen_raw_hashes = {}
        probed_mkvs = []
        for idx, fn in enumerate(mkvs):
            src_f = os.path.join(sub, fn)
            try:
                sz = os.path.getsize(src_f)
                with open(src_f, "rb") as _fh:
                    sig = _hashlib.md5(_fh.read(2 * 1024 * 1024) + str(sz).encode()).hexdigest()
                if sz >= 50 * 1024 * 1024 and sig in seen_raw_hashes:
                    os.remove(src_f)
                    log_rename_event("RAW_TV_DUP_DELETED", fn, "DELETED", f"Identical duplicate of {seen_raw_hashes[sig]}")
                    log(f"   -> Raw Pre-Filter: Deleted duplicate DVD title pointer {fn} (identical to {seen_raw_hashes[sig]})", max_lines)
                    continue
                seen_raw_hashes[sig] = fn
            except Exception:
                pass
            info = probe_media(src_f) or {}
            probed_mkvs.append((idx, fn, src_f, float(info.get("duration_mins") or 0.0)))
        valid_durs = sorted(d for _, _, _, d in probed_mkvs if d >= 18.0)
        eff_rt = avg_rt if avg_rt > 0 else (valid_durs[len(valid_durs) // 2] if valid_durs else 0.0)
        std_ep_count = sum(1 for _, _, _, d in probed_mkvs if eff_rt > 0 and eff_rt * 0.72 <= d <= eff_rt * 1.32)
        for _chk_dir in (season_raw, season_fin):
            if os.path.isdir(_chk_dir):
                for _ef in os.listdir(_chk_dir):
                    if _ef.startswith(".") or not _ef.lower().endswith((".mkv", ".mp4")):
                        continue
                    _ei = probe_media(os.path.join(_chk_dir, _ef)) or {}
                    _ed = float(_ei.get("duration_mins") or 0.0)
                    if eff_rt > 0 and eff_rt * 0.72 <= _ed <= eff_rt * 1.32:
                        std_ep_count += 1

        for idx, fn, src_f, dur in probed_mkvs:
            m_t = re.search(r"_t(\d+)", fn, re.I)
            trk = int(m_t.group(1)) if m_t else idx
            allow_double = (eff_rt > 0 and eff_rt * 1.50 <= dur <= eff_rt * 2.25 and std_ep_count < 3)
            if (eff_rt > 0 and dur > eff_rt * 1.35 and not allow_double) or dur > 110.0:
                if std_ep_count >= 2:
                    os.remove(src_f)
                    log_rename_event("RAW_TV_PLAYALL_DELETED", fn, "DELETED", f"Auto-deleted duplicate Play-All ({dur:.0f}m)")
                    log(f"   -> Raw Pre-Filter: Auto-deleted duplicate Play-All ({dur:.1f}m): {fn}", max_lines)
                else:
                    q_dir = os.path.join(MEDIA_DIR, "quarantine", "tv_review", show_label)
                    saved = _move_no_overwrite(src_f, q_dir, f"{show_label} - S{det_s:02d}D{disc_num:02d} - PlayAll_Review ({dur:.0f}m).mkv")
                    log_rename_event("RAW_TV_QUARANTINE", fn, f"quarantine/tv_review/{show_label}/{saved}", "Pre-HandBrake Play-All filter (no split episodes found)")
                    log(f"   -> Raw Pre-Filter: Quarantined sole Play-All ({dur:.1f}m): {saved}", max_lines)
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
