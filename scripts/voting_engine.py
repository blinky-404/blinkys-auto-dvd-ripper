"""Multi-pass AI label cleanup, TMDB candidate ranking, and AI Vision fallback engine."""
import os
import re
import time
import shutil
from platform_utils import current_cpu_pct, log, log_rename_event
from metadata_lookup import (
    query_database,
    get_tmdb_runtime,
    ai_clean_movie_label,
    search_tmdb_movie_candidates,
    ai_pick_best_tmdb_candidate,
)
from ai_vision import identify_with_ai, pick_secondary_ollama_model


def resolve_title_consensus(fpath, fname, info, query, cfg):
    stem, ext = os.path.splitext(fname)
    mode = cfg.get("IDENTIFY_MODE", "db_then_ai").strip()
    token = (cfg.get("TMDB_TOKEN", "") or cfg.get("TMDB_API_KEY", "")).strip()
    actual_mins = info["duration_secs"] / 60.0
    clean_stem = re.sub(r"_AI_HOLD$", "", stem, flags=re.I)

    tmdb_cand = None
    if mode in ("db_only", "db_then_ai"):
        # Step 1: AI cleans up raw disc/file label first
        ai_title = ai_clean_movie_label(clean_stem, cfg) if mode == "db_then_ai" else ""
        if ai_title and query and ai_title.lower() != query.lower():
            log_rename_event("AI_TYPO_FIX", query or clean_stem, ai_title, fname)

        # Step 2 & 3: Search TMDB for all candidates & let AI pick best using context, US origin & runtime (+Extended cut variance)
        cands = search_tmdb_movie_candidates([ai_title, query], cfg)
        picked_title, reason = ai_pick_best_tmdb_candidate(clean_stem, ai_title, actual_mins, cands, cfg)
        if picked_title:
            log(f"   -> CONFIRMED ({reason}) -> '{picked_title}'")
            return picked_title, False, False, None

        # Legacy OMDb/TMDB fallback if TMDB token is absent or no candidate matched
        for q_try in [ai_title, query]:
            if not q_try:
                continue
            cand = query_database(q_try, info.get("duration_mins", 0), cfg)
            if cand:
                ym = re.search(r"\((\d{4})\)", cand)
                yr = ym.group(1) if ym else None
                rt = get_tmdb_runtime(cand, yr, token)
                if actual_mins < 45 or rt is None or (-12.0 <= (actual_mins - rt) <= 38.0):
                    log(f"   -> CONFIRMED (DB='{cand}', rt={rt}m~{actual_mins:.0f}m) -> '{cand}'")
                    return cand, False, False, None
                tmdb_cand = cand

    # Step 4: Fallback to AI Vision video screenshots only if text+TMDB found no match
    tmp_snap = f"/tmp/grid_{int(time.time() * 1000)}.jpg"
    has_snap = False
    votes = {}
    if tmdb_cand:
        votes[tmdb_cand] = ["TMDB"]

    if mode in ("ai_only", "db_then_ai"):
        hb_busy = any("HandBrakeCLI" in open(f"/proc/{p}/comm").read() for p in os.listdir("/proc") if p.isdigit() and os.path.exists(f"/proc/{p}/comm"))
        cpu_now = current_cpu_pct()
        if cpu_now >= 55.0 or hb_busy:
            if "_AI_HOLD" not in stem:
                hold_path = os.path.join(os.path.dirname(fpath), f"{stem}_AI_HOLD{ext}")
                shutil.move(fpath, hold_path)
                log_rename_event("AI_HOLD", fname, f"{stem}_AI_HOLD{ext}", f"CPU {cpu_now}% / HB busy")
                log(f"   -> Deferring AI Vision screenshots (CPU {cpu_now}% / HB busy): tagged {stem}_AI_HOLD{ext}")
            return None, False, True, None

        ai1 = cfg.get("LOCAL_AI_MODEL", "gemma3:4b").strip()
        ai2 = pick_secondary_ollama_model(ai1, cfg) or cfg.get("SECONDARY_AI_MODEL", "").strip()
        for m_label, m_name in [("AI1", ai1), ("AI2", ai2)]:
            if not m_name or m_name.lower() == "none":
                continue
            guess = identify_with_ai(fpath, info["duration_secs"], "/tmp/ai_scans", cfg, model_name=m_name)
            if os.path.exists("/tmp/ai_scans/preview_grid.jpg"):
                shutil.copyfile("/tmp/ai_scans/preview_grid.jpg", tmp_snap)
                has_snap = True
            if guess:
                clean_g = re.sub(r"\s*\(\d{4}\)", "", guess).strip()
                resolved = query_database(clean_g, info.get("duration_mins", 0), cfg) or guess
                votes.setdefault(resolved, []).append(f"{m_label}:{m_name}")
                ym = re.search(r"\((\d{4})\)", resolved)
                yr = ym.group(1) if ym else None
                rt = get_tmdb_runtime(resolved, yr, token)
                if rt is not None and (-12.0 <= (actual_mins - rt) <= 38.0) and f"Runtime({rt}m)" not in votes[resolved]:
                    votes[resolved].append(f"Runtime({rt}m)")

    best_title, best_factors = None, []
    for cand, flist in votes.items():
        if len(flist) > len(best_factors):
            best_title, best_factors = cand, flist

    if best_title and len(best_factors) >= 2:
        log(f"   -> 2-of-4 CONFIRMED ({len(best_factors)}/4: {', '.join(best_factors)}) -> '{best_title}'")
        return best_title, False, False, (tmp_snap if has_snap else None)

    summary = "; ".join(f"{k}:[{','.join(v)}]" for k, v in votes.items()) or "no votes"
    log(f"   -> 2-of-4 NOT MET ({summary}); routing to finished/ with (Unmatched) tag.")
    fallback = re.sub(r"\s*_?AI[_\s]+HOLD\b", "", re.sub(r'[\\/:*?"<>|]', "", (query or clean_stem)), flags=re.I).strip() or "Unknown_Disc"
    return f"{fallback} (Unmatched)", True, False, (tmp_snap if has_snap else None)
