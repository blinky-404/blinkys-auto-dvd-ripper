"""2-of-4 multi-pass database and AI Vision consensus voting engine."""
import os
import re
import time
import shutil
from platform_utils import current_cpu_pct, log, log_rename_event
from metadata_lookup import query_database, get_tmdb_runtime
from ai_vision import identify_with_ai, pick_secondary_ollama_model, normalize_disc_label_with_ai


def resolve_title_consensus(fpath, fname, info, query, cfg):
    stem, ext = os.path.splitext(fname)
    mode = cfg.get("IDENTIFY_MODE", "db_then_ai").strip()
    token = cfg.get("TMDB_TOKEN", "")
    actual_mins = info["duration_secs"] / 60.0
    factors_log = []

    tmdb_cand = None
    if mode in ("db_only", "db_then_ai") and query:
        tmdb_cand = query_database(query, info.get("duration_mins", 0), cfg)
        if not tmdb_cand and mode == "db_then_ai" and current_cpu_pct() < 55.0:
            fixed_q = normalize_disc_label_with_ai(stem, cfg)
            if fixed_q and fixed_q.lower() != query.lower():
                log_rename_event("AI_TYPO_FIX", query, fixed_q, fname)
                tmdb_cand = query_database(fixed_q, info.get("duration_mins", 0), cfg)

    if tmdb_cand:
        factors_log.append(f"TMDB='{tmdb_cand}'")
        ym = re.search(r"\((\d{4})\)", tmdb_cand)
        yr = ym.group(1) if ym else None
        rt = get_tmdb_runtime(tmdb_cand, yr, token)
        if actual_mins < 45 or (rt is not None and abs(rt - actual_mins) <= 14.0):
            factors_log.append(f"RuntimeOK({rt}m~{actual_mins:.0f}m)")
            log(f"   -> 2-of-4 CONFIRMED ({', '.join(factors_log)}) -> '{tmdb_cand}'")
            return tmdb_cand, False, False, None
        factors_log.append(f"RuntimeMISMATCH({rt}m!={actual_mins:.0f}m)")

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
                hold_path = os.path.join(
                    os.path.dirname(fpath), f"{stem}_AI_HOLD{ext}"
                )
                shutil.move(fpath, hold_path)
                log_rename_event("AI_HOLD", fname, f"{stem}_AI_HOLD{ext}", f"CPU {cpu_now}%")
                log(
                    f"   -> CPU load at {cpu_now}% (>= 70%); tagged "
                    f"{stem}_AI_HOLD{ext} in to_organize/ until CPU < 70%."
                )
            return None, False, True, None

        ai1 = cfg.get("LOCAL_AI_MODEL", "gemma3:4b").strip()
        ai2 = pick_secondary_ollama_model(ai1, cfg) or cfg.get(
            "SECONDARY_AI_MODEL", ""
        ).strip()
        for m_label, m_name in [("AI1", ai1), ("AI2", ai2)]:
            if not m_name or m_name.lower() == "none":
                continue
            guess = identify_with_ai(
                fpath, info["duration_secs"], "/tmp/ai_scans", cfg, model_name=m_name
            )
            if os.path.exists("/tmp/ai_scans/preview_grid.jpg"):
                shutil.copyfile("/tmp/ai_scans/preview_grid.jpg", tmp_snap)
                has_snap = True
            if guess:
                clean_g = re.sub(r"\s*\(\d{4}\)", "", guess).strip()
                resolved = (
                    query_database(clean_g, info.get("duration_mins", 0), cfg)
                    or guess
                )
                votes.setdefault(resolved, []).append(f"{m_label}:{m_name}")
                ym = re.search(r"\((\d{4})\)", resolved)
                yr = ym.group(1) if ym else None
                rt = get_tmdb_runtime(resolved, yr, token)
                if (
                    rt is not None
                    and abs(rt - actual_mins) <= 14.0
                    and f"Runtime({rt}m)" not in votes[resolved]
                ):
                    votes[resolved].append(f"Runtime({rt}m)")

    best_title, best_factors = None, []
    for cand, flist in votes.items():
        if len(flist) > len(best_factors):
            best_title, best_factors = cand, flist

    if best_title and len(best_factors) >= 2:
        log(
            f"   -> 2-of-4 CONFIRMED ({len(best_factors)}/4: "
            f"{', '.join(best_factors)}) -> '{best_title}'"
        )
        return best_title, False, False, (tmp_snap if has_snap else None)

    summary = "; ".join(f"{k}:[{','.join(v)}]" for k, v in votes.items()) or "no votes"
    log(f"   -> 2-of-4 NOT MET ({summary}); routing to finished/ with (Unmatched) tag.")
    fallback = re.sub(
        r'[\\/:*?"<>|]', "", (query or stem.replace("_AI_HOLD", ""))
    ).strip() or "Unknown_Disc"
    return f"{fallback} (Unmatched)", True, False, (tmp_snap if has_snap else None)
