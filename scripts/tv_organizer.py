#!/usr/bin/env python3
"""TV series episode identification, TMDB/AI matching, and season routing."""
import json, os, re, shutil, urllib.parse, urllib.request
from platform_utils import MEDIA_DIR, CONF_FILE, log, log_rename_event
from metadata_lookup import extract_search_query, _http_get_json, resolve_source_title, is_generic_name
from voting_engine import resolve_title_consensus

TMDB_BASE = "https:" + chr(47)*2 + "api.themoviedb.org/3"

def _persist_tv_keys(updates):
    lines = open(CONF_FILE, encoding="utf-8", errors="ignore").readlines() if os.path.exists(CONF_FILE) else []
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    seen, out = set(), []
    for line in lines:
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in updates:
                v = str(updates[k])
                fmt = v if v.lower() in ("true", "false") or v.isdigit() else f'"{v}"'
                out.append(f"{k}={fmt}\n")
                seen.add(k)
                continue
        out.append(line)
    for k, v in updates.items():
        if k not in seen:
            v = str(v)
            fmt = v if v.lower() in ("true", "false") or v.isdigit() else f'"{v}"'
            out.append(f"{k}={fmt}\n")
    os.makedirs(os.path.dirname(CONF_FILE), exist_ok=True)
    open(CONF_FILE, "w", encoding="utf-8").writelines(out)

def _safe_name(s):
    return re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|]', "", str(s or ""))).strip()

def _tv_get_json(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "BlinkyRipper/2.4"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))

def lookup_tmdb_tv_season(show_query, season_num, token):
    if not show_query:
        return None
    if token:
        try:
            is_v4 = len(token) > 40
            hdrs = {"Authorization": f"Bearer {token}", "accept": "application/json"} if is_v4 else {"accept": "application/json"}
            k_q = "" if is_v4 else f"&api_key={urllib.parse.quote(token)}"
            url = f"{TMDB_BASE}/search/tv?query={urllib.parse.quote(show_query)}&include_adult=false&language=en-US&page=1{k_q}"
            res = _tv_get_json(url, hdrs).get("results", [])
            if res:
                q_norm = re.sub(r"[^a-z0-9 ]", "", show_query.lower()).strip()
                def _tv_score(r):
                    sc = float(r.get("popularity") or 0)
                    nm = re.sub(r"[^a-z0-9 ]", "", (r.get("name") or "").lower()).strip()
                    if nm == q_norm:
                        sc += 250.0
                    elif nm.startswith(q_norm):
                        sc += 80.0
                    if "US" in (r.get("origin_country") or []) or r.get("original_language") == "en":
                        sc += 100.0
                    if int(r.get("vote_count") or 0) >= 20:
                        sc += 40.0
                    return sc
                res.sort(key=_tv_score, reverse=True)
                best = res[0]
                tv_id = best.get("id")
                name = best.get("name") or show_query
                yr = (best.get("first_air_date") or "")[:4]
                show_label = f"{name} ({yr})" if yr else name
                ep_runtimes, ep_titles = {}, {}
                if tv_id:
                    s_data = _tv_get_json(f"{TMDB_BASE}/tv/{tv_id}/season/{int(season_num)}?language=en-US{k_q}", hdrs)
                    for ep in s_data.get("episodes", []):
                        enum = int(ep.get("episode_number") or 0)
                        if enum > 0:
                            if ep.get("runtime"):
                                ep_runtimes[enum] = float(ep["runtime"])
                            if ep.get("name"):
                                ep_titles[enum] = _safe_name(ep["name"])
                avg_rt = (sum(ep_runtimes.values()) / len(ep_runtimes)) if ep_runtimes else 0.0
                return {"show_label": _safe_name(show_label), "tv_id": tv_id, "season": int(season_num), "ep_runtimes": ep_runtimes, "ep_titles": ep_titles, "avg_runtime": avg_rt}
        except Exception:
            pass
    try:
        tvm_host = "api." + "tvmaze" + ".com"
        tvm_url = "https:" + chr(47)*2 + f"{tvm_host}/singlesearch/shows?q={urllib.parse.quote(show_query)}&embed=episodes"
        show_data = _tv_get_json(tvm_url)
        if show_data and show_data.get("name"):
            name = show_data["name"]
            yr = (show_data.get("premiered") or "")[:4]
            show_label = f"{name} ({yr})" if yr else name
            ep_runtimes, ep_titles = {}, {}
            for ep in show_data.get("_embedded", {}).get("episodes", []):
                if int(ep.get("season") or 0) == int(season_num):
                    enum = int(ep.get("number") or 0)
                    if enum > 0:
                        if ep.get("runtime"):
                            ep_runtimes[enum] = float(ep["runtime"])
                        if ep.get("name"):
                            ep_titles[enum] = _safe_name(ep["name"])
            avg_rt = (sum(ep_runtimes.values()) / len(ep_runtimes)) if ep_runtimes else 0.0
            return {"show_label": _safe_name(show_label), "tv_id": show_data.get("id"), "season": int(season_num), "ep_runtimes": ep_runtimes, "ep_titles": ep_titles, "avg_runtime": avg_rt}
    except Exception:
        pass
    return None

def parse_disc_sort_key(fpath):
    fname = os.path.basename(fpath)
    stem, _ = os.path.splitext(fname)
    m_disc = re.search(r"(?:DISC|DISK|S\d{1,2}D|D)[_\s-]*(\d{1,2})\b", stem, re.I)
    disc_num = int(m_disc.group(1)) if m_disc else 1
    mtime = os.path.getmtime(fpath) if os.path.exists(fpath) else 0.0
    m_t2 = re.search(r"_t(\d+)", stem)
    trk = int(m_t2.group(1)) if m_t2 else 0
    return (disc_num, mtime, trk, fname.lower())

def parse_explicit_sxxexx(stem):
    m = re.search(r"S(\d{1,2})[._\s-]*E(\d{1,3})", stem, re.I)
    if m:
        return int(m.group(1)), int(m.group(2))
    m2 = re.search(r"\b(\d{1,2})x(\d{1,3})\b", stem, re.I)
    return (int(m2.group(1)), int(m2.group(2))) if m2 else (None, None)

def _move_no_overwrite(src_path, dest_dir, out_name):
    os.makedirs(dest_dir, exist_ok=True)
    target = os.path.join(dest_dir, out_name)
    if os.path.exists(target):
        b, e = os.path.splitext(out_name)
        n = 2
        while os.path.exists(os.path.join(dest_dir, f"{b} ({n}){e}")):
            n += 1
        out_name = f"{b} ({n}){e}"
        target = os.path.join(dest_dir, out_name)
    shutil.move(src_path, target)
    return out_name

def _pipeline_still_active():
    raw_dir = os.path.join(MEDIA_DIR, "raw")
    if os.path.isdir(raw_dir) and any(f.lower().endswith(".mkv") for f in os.listdir(raw_dir)):
        return True
    for pid in os.listdir("/proc"):
        if pid.isdigit() and os.path.exists(f"/proc/{pid}/comm"):
            try:
                with open(f"/proc/{pid}/comm") as cf:
                    c = cf.read().strip()
                if c in ("makemkvcon", "HandBrakeCLI"):
                    return True
            except Exception:
                pass
    return False

def _check_disc_mismatch(raw_title, show_input, season_num, next_ep):
    if is_generic_name(raw_title):
        return None
    clean = re.sub(r"[_.-]+", " ", raw_title).strip()
    m_s = re.search(r"(?:SEASON\s*|\bS)(\d{1,2})(?:\b|D\d|E\d|_)", clean, re.I)
    if m_s and int(m_s.group(1)) != int(season_num):
        return f"Disc label indicates Season {int(m_s.group(1))}, expected Season {season_num}"
    strip_generic = re.sub(r"\b(SEASON|DISC|DISK|DVD|VIDEO|VOLUME|VOL|PART|PT|NTSC|PAL|16X9|4X3|S\d+|D\d+|\d+)\b", " ", clean, flags=re.I)
    disc_words = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", strip_generic)}
    show_words = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", show_input)}
    if disc_words and show_words and not (disc_words & show_words):
        return f"Disc label '{raw_title}' does not match Show '{show_input}'"
    return None

def _scan_existing_episodes(season_dir):
    taken = set()
    if os.path.isdir(season_dir):
        for fn in os.listdir(season_dir):
            m = re.search(r"S\d{1,2}E(\d{1,3})", fn, re.I)
            if m:
                taken.add(int(m.group(1)))
    return taken

def _match_episode_via_ai(fpath, dur_mins, ep_titles, cfg):
    if not ep_titles or cfg.get("AI_PROVIDER", "none") == "none" or cfg.get("IDENTIFY_MODE", "db_then_ai") == "db_only":
        return None
    from platform_utils import current_cpu_pct
    hb_busy = any("HandBrakeCLI" in open(f"/proc/{p}/comm").read() for p in os.listdir("/proc") if p.isdigit() and os.path.exists(f"/proc/{p}/comm"))
    if current_cpu_pct() >= 55.0 or hb_busy:
        return None
    try:
        from ai_vision import identify_with_ai
        listing = "\n".join(f"{k}: {v}" for k, v in sorted(ep_titles.items()))
        ai_cfg = dict(cfg)
        ai_cfg["AI_PROMPT_VISION"] = (
            "Read any episode title text shown on screen in these opening frames. "
            "Match it to one of the episodes below and reply ONLY with the episode number (digits only) or UNKNOWN:\n"
            + listing
        )
        ans = str(identify_with_ai(fpath, min(240.0, max(60.0, dur_mins * 60.0)), "/tmp", ai_cfg) or "").strip()
        ans = re.sub(r"\bseason\s*\d+\b", "", ans, flags=re.I).strip()
        m = re.search(r"\b(\d{1,3})\b", ans)
        if m:
            num = int(m.group(1))
            if num in ep_titles:
                return num
    except Exception:
        pass
    return None

def route_tv_batch(items, cfg):
    max_lines = int(cfg.get("LOG_MAX_LINES") or 500)
    auto_mode = cfg.get("TV_AUTO_MODE", "true").lower() != "false"
    show_input = cfg.get("TV_SHOW_NAME", "").strip()
    season_num = max(1, int(cfg.get("TV_SEASON", 1) or 1))
    next_ep = max(1, int(cfg.get("TV_NEXT_EPISODE", 1) or 1))
    token = cfg.get("TMDB_TOKEN", "").strip() or cfg.get("TMDB_API_KEY", "").strip()
    guided = (not auto_mode) and bool(show_input)
    if guided and cfg.get("_SKIP_PIPELINE_HOLD") != "true" and _pipeline_still_active():
        log("   -> TV Mode Hold: Waiting for active rip/encode to finish so multi-drive discs sort in order", max_lines)
        return
    season_meta = lookup_tmdb_tv_season(show_input, season_num, token) if guided else None
    show_label = season_meta["show_label"] if season_meta else (_safe_name(show_input) if guided else "")

    import hashlib as _hashlib
    seen_tv_sigs = {}
    unique_items = []
    for it in sorted(items, key=lambda x: parse_disc_sort_key(x["fpath"])):
        try:
            sz = os.path.getsize(it["fpath"])
            with open(it["fpath"], "rb") as _fh:
                sig = _hashlib.md5(_fh.read(2 * 1024 * 1024) + str(sz).encode()).hexdigest()
            if sz >= 50 * 1024 * 1024 and sig in seen_tv_sigs:
                os.remove(it["fpath"])
                log_rename_event("TV_DUP_DELETED", it["fname"], "DELETED", f"Identical duplicate of {seen_tv_sigs[sig]}")
                log(f"   -> TV Duplicate Track Auto-Deleted: {it['fname']} (identical to {seen_tv_sigs[sig]})", max_lines)
                continue
            seen_tv_sigs[sig] = it["fname"]
        except Exception:
            pass
        unique_items.append(it)

    for it in unique_items:
        fpath, fname, info = it["fpath"], it["fname"], it["info"]
        stem, ext = os.path.splitext(fname)
        dur = float(info.get("duration_mins") or 0.0)
        item_guided = guided
        item_show_label = show_label
        item_season_meta = season_meta
        item_season_num = season_num
        m_file_s = re.search(r"(?:^|[\s._-])S(\d{1,2})(?:D\d|E\d|[\s._-]|$)", stem, re.I)
        if m_file_s and 1 <= int(m_file_s.group(1)) <= 99:
            file_s = int(m_file_s.group(1))
            if file_s != item_season_num:
                item_season_num = file_s
                item_guided = False
        if item_guided:
            raw_lbl = resolve_source_title(fpath, fname)
            c_lbl = re.sub(r"[^a-z0-9]", "", raw_lbl.lower())
            c_inp = re.sub(r"[^a-z0-9]", "", show_input.lower())
            same_compact = c_lbl and c_inp and (c_inp in c_lbl or c_lbl in c_inp)
            mismatch = None if same_compact else _check_disc_mismatch(raw_lbl, show_input, season_num, next_ep)
            if mismatch:
                log(f"   -> TV Hint Ignored ({mismatch}) — falling back to disc label auto-ID", max_lines)
                item_guided = False
            durs = sorted(float(x["info"].get("duration_mins") or 0) for x in items if float(x["info"].get("duration_mins") or 0) >= 18.0)
            batch_med = durs[len(durs)//2] if durs else 0.0
            avg_rt = (season_meta["avg_runtime"] if (season_meta and season_meta["avg_runtime"] > 0) else batch_med)
            disc_key = (re.search(r"(?:DISC|DISK|S\d{1,2}D|D)[_\s-]*(\d{1,2})\b", resolve_source_title(fpath, fname), re.I) or [None, "1"])[1]
            same_disc_std = sum(
                1 for x in items
                if ((re.search(r"(?:DISC|DISK|S\d{1,2}D|D)[_\s-]*(\d{1,2})\b", resolve_source_title(x["fpath"], x["fname"]), re.I) or [None, "1"])[1] == disc_key)
                and avg_rt > 0 and avg_rt * 0.72 <= float(x["info"].get("duration_mins") or 0) <= avg_rt * 1.32
            )
            allow_tv_double = (avg_rt > 0 and avg_rt * 1.50 <= dur <= avg_rt * 2.25 and same_disc_std < 3)
            if (avg_rt > 0 and dur > avg_rt * 1.35 and not allow_tv_double) or dur > 110.0:
                if same_disc_std >= 2 or len(items) >= 3:
                    os.remove(fpath)
                    log_rename_event("TV_PLAYALL_DELETED", fname, "DELETED", f"Auto-deleted duplicate Play-All track ({dur:.0f}m)")
                    log(f"   -> TV Play-All Auto-Deleted ({dur:.1f}m): {fname}", max_lines)
                else:
                    q_dir = os.path.join(MEDIA_DIR, "quarantine", "tv_review", show_label)
                    saved = _move_no_overwrite(fpath, q_dir, f"{show_label} - S{item_season_num:02d} - PlayAll_Review ({dur:.0f}m){ext}")
                    log_rename_event("TV_QUARANTINE", fname, f"quarantine/tv_review/{show_label}/{saved}", "Oversized Play-All track (sole track)")
                    log(f"   -> TV Quarantine (Sole Play-All {dur:.1f}m): {saved}", max_lines)
                continue
            if (avg_rt > 0 and dur < avg_rt * 0.65) or (avg_rt == 0 and dur < 12.0):
                s_dir = os.path.join(MEDIA_DIR, "short_videos", show_label)
                saved = _move_no_overwrite(fpath, s_dir, f"{show_label} - S{item_season_num:02d} - Extra ({dur:.1f}m){ext}")
                log_rename_event("TV_EXTRA", fname, f"short_videos/{show_label}/{saved}", "Short TV bonus clip")
                log(f"   -> TV Bonus Extra ({dur:.1f}m): {saved}", max_lines)
                continue
            season_dir = os.path.join(MEDIA_DIR, "finished", show_label, f"Season {item_season_num:02d}")
            taken_eps = _scan_existing_episodes(season_dir)
            exp_s, exp_e = parse_explicit_sxxexx(stem)
            ai_ep = _match_episode_via_ai(fpath, dur, season_meta["ep_titles"] if season_meta else {}, cfg)
            if exp_s == season_num and exp_e and exp_e not in taken_eps:
                ep_num = exp_e
            elif ai_ep and ai_ep not in taken_eps:
                ep_num = ai_ep
            else:
                m_d = re.search(r"(?:DISC|DISK|S\d{1,2}D|D)[_\s-]*(\d{1,2})\b", raw_lbl, re.I)
                disc_n = int(m_d.group(1)) if m_d else 1
                base_ep = ((disc_n - 1) * 4 + 1) if (disc_n > 1 and not taken_eps) else next_ep
                ep_num = base_ep
                while ep_num in taken_eps:
                    ep_num += 1
            is_double = bool(avg_rt > 0 and (avg_rt * 1.65 <= dur <= avg_rt * 2.35) and (ep_num + 1) not in taken_eps)
            ep_title = season_meta["ep_titles"].get(ep_num, "") if season_meta else ""
            if is_double:
                ep2 = season_meta["ep_titles"].get(ep_num + 1, "") if season_meta else ""
                ct = f"{ep_title} & {ep2}" if (ep_title and ep2) else (ep_title or ep2)
                ep_suffix = f" - {ct}" if ct else ""
                target_name = f"{show_label} - S{item_season_num:02d}E{ep_num:02d}-E{ep_num+1:02d}{ep_suffix}{ext}"
            else:
                ep_suffix = f" - {ep_title}" if ep_title else ""
                target_name = f"{show_label} - S{item_season_num:02d}E{ep_num:02d}{ep_suffix}{ext}"
            if os.path.exists(os.path.join(season_dir, target_name)):
                q_dir = os.path.join(MEDIA_DIR, "quarantine", "tv_review", show_label)
                saved = _move_no_overwrite(fpath, q_dir, target_name)
                log_rename_event("TV_COLLISION", fname, f"quarantine/tv_review/{show_label}/{saved}", "Prevented episode overwrite")
                log(f"   -> TV Collision Guard: {target_name} moved to quarantine/tv_review/", max_lines)
                continue
            saved = _move_no_overwrite(fpath, season_dir, target_name)
            log_rename_event("TV_ORGANIZED", fname, f"finished/{show_label}/Season {season_num:02d}/{saved}", f"Guided S{season_num:02d}E{ep_num:02d}")
            log(f"   -> TV Organized: finished/{show_label}/Season {season_num:02d}/{saved}", max_lines)
            taken_eps.add(ep_num)
            if is_double:
                taken_eps.add(ep_num + 1)
            low_open = 1
            while low_open in taken_eps:
                low_open += 1
            next_ep = low_open
            _persist_tv_keys({"TV_NEXT_EPISODE": str(next_ep)})
        else:
            raw_title = resolve_source_title(fpath, fname)
            base_lbl = re.sub(r"(?<=[A-Za-z0-9])-[A-Za-z0-9]{6}(?=\s|-|_|$)", "", re.sub(r"\s*-\s*(?:[A-Z]\d+_t\d+|S\d+(?:D\d+|E\d+)).*$", "", raw_title, flags=re.I)).strip()
            clean_lbl = re.sub(r"[_.-]+", " ", base_lbl).strip()
            m_s = re.search(r"(?:SEASON\s*|\bS)(\d{1,2})(?:\b|D\d|E\d|_)", re.sub(r"[_.-]+", " ", f"{raw_title} {stem}"), re.I)
            exp_s, exp_e = parse_explicit_sxxexx(stem)
            det_s = exp_s or (int(m_s.group(1)) if m_s and 1 <= int(m_s.group(1)) <= 99 else 1)
            stripped = re.sub(r"\b(SEASON|DISC|DISK|DVD|VOLUME|VOL|PART|PT)\s*\d{1,2}\b|\bS\d{1,2}(?:E\d{1,3}|D\d{1,2})?\b", " ", clean_lbl, flags=re.I)
            query = extract_search_query(stripped) or extract_search_query(base_lbl)
            s_meta = lookup_tmdb_tv_season(query, det_s, token) if query else None
            if not s_meta:
                c_title = re.sub(r"[^A-Za-z0-9 &:'!-]", "", query or "").strip()
                if len(re.sub(r"[^A-Za-z]", "", c_title)) < 2:
                    tv_cfg = dict(cfg)
                    tv_cfg["PRIMARY_DB"] = "tvmaze" if cfg.get("PRIMARY_DB") == "musicbrainz" else cfg.get("PRIMARY_DB", "tmdb")
                    title, held = (query.title(), False) if (query and len(re.sub(r"[^A-Za-z]", "", query)) >= 3) else resolve_title_consensus(fpath, fname, info, query, tv_cfg)[:2]
                    if held or not title:
                        continue
                    c_title = re.sub(r"[^A-Za-z0-9 &:'!-]", "", re.sub(r"\s*\(\d{4}\)", "", title)).strip() or "Unknown Show"
                else:
                    c_title = c_title.title() if c_title.isupper() else c_title
                fin_root = os.path.join(MEDIA_DIR, "finished")
                existing = next((d for d in (os.listdir(fin_root) if os.path.isdir(fin_root) else []) if d.lower().startswith(c_title.lower())), None)
                s_meta = lookup_tmdb_tv_season(c_title, det_s, token) or {"show_label": existing or _safe_name(c_title), "season": det_s, "ep_runtimes": {}, "ep_titles": {}, "avg_runtime": 0.0}
            safe_show = s_meta["show_label"]
            durs = sorted(float(x["info"].get("duration_mins") or 0) for x in items if float(x["info"].get("duration_mins") or 0) >= 18.0)
            avg_rt = s_meta["avg_runtime"] if s_meta["avg_runtime"] > 0 else (durs[len(durs)//2] if durs else 0.0)
            disc_key = (re.search(r"(?:DISC|DISK|S\d{1,2}D|D)[_\s-]*(\d{1,2})\b", resolve_source_title(fpath, fname), re.I) or [None, "1"])[1]
            same_disc_std = sum(
                1 for x in items
                if ((re.search(r"(?:DISC|DISK|S\d{1,2}D|D)[_\s-]*(\d{1,2})\b", resolve_source_title(x["fpath"], x["fname"]), re.I) or [None, "1"])[1] == disc_key)
                and avg_rt > 0 and avg_rt * 0.72 <= float(x["info"].get("duration_mins") or 0) <= avg_rt * 1.32
            )
            allow_tv_double = (avg_rt > 0 and avg_rt * 1.50 <= dur <= avg_rt * 2.25 and same_disc_std < 3)
            if (avg_rt > 0 and dur > avg_rt * 1.35 and not allow_tv_double) or dur > 110.0:
                if dur > 110.0 or same_disc_std >= 2 or len(items) >= 3:
                    os.remove(fpath)
                    log_rename_event("TV_PLAYALL_DELETED", fname, "DELETED", f"Auto-deleted duplicate Play-All track ({dur:.0f}m)")
                    log(f"   -> Auto TV Play-All Deleted ({dur:.1f}m): {fname}", max_lines)
                else:
                    q_dir = os.path.join(MEDIA_DIR, "quarantine", "tv_review", safe_show)
                    saved = _move_no_overwrite(fpath, q_dir, f"{safe_show} - S{det_s:02d} - PlayAll_Review ({dur:.0f}m){ext}")
                    log_rename_event("TV_QUARANTINE", fname, f"quarantine/tv_review/{safe_show}/{saved}", "Oversized Play-All track (sole track)")
                    log(f"   -> Auto TV Quarantine (Sole Play-All {dur:.1f}m): {saved}", max_lines)
                continue
            if (avg_rt > 0 and dur < avg_rt * 0.65) or (avg_rt == 0 and dur < 12.0):
                e_dir = os.path.join(MEDIA_DIR, "short_videos", safe_show)
                saved = _move_no_overwrite(fpath, e_dir, f"{safe_show} - S{det_s:02d} - Extra ({dur:.1f}m){ext}")
                log_rename_event("TV_EXTRA", fname, f"short_videos/{safe_show}/{saved}", "Short TV bonus clip")
                log(f"   -> Auto TV Bonus Extra ({dur:.1f}m): {saved}", max_lines)
                continue
            s_dir = os.path.join(MEDIA_DIR, "finished", safe_show, f"Season {det_s:02d}")
            taken = _scan_existing_episodes(s_dir)
            ai_ep = _match_episode_via_ai(fpath, dur, s_meta.get("ep_titles", {}), cfg)
            if exp_s == det_s and exp_e and exp_e not in taken:
                ep_num = exp_e
            elif ai_ep and ai_ep not in taken:
                ep_num = ai_ep
            else:
                m_d = re.search(r"(?:DISC|DISK|S\d{1,2}D|D)[_\s-]*(\d{1,2})\b", raw_title, re.I)
                disc_n = int(m_d.group(1)) if m_d else 1
                ep_num = ((disc_n - 1) * 4 + 1) if (disc_n > 1 and not taken) else 1
                while ep_num in taken:
                    ep_num += 1
            is_dbl = bool(avg_rt > 0 and (avg_rt * 1.65 <= dur <= avg_rt * 2.25) and (ep_num + 1) not in taken)
            ep_t = s_meta.get("ep_titles", {}).get(ep_num, "")
            if is_dbl:
                ep2_t = s_meta.get("ep_titles", {}).get(ep_num + 1, "")
                ct = f"{ep_t} & {ep2_t}" if (ep_t and ep2_t) else (ep_t or ep2_t)
                out_n = f"{safe_show} - S{det_s:02d}E{ep_num:02d}-E{ep_num+1:02d}{' - ' + ct if ct else ''}{ext}"
            else:
                out_n = f"{safe_show} - S{det_s:02d}E{ep_num:02d}{' - ' + ep_t if ep_t else ''}{ext}"
            if os.path.exists(os.path.join(s_dir, out_n)):
                q_dir = os.path.join(MEDIA_DIR, "quarantine", "tv_review", safe_show)
                saved = _move_no_overwrite(fpath, q_dir, out_n)
                log_rename_event("TV_COLLISION", fname, f"quarantine/tv_review/{safe_show}/{saved}", "Prevented Auto TV episode overwrite")
                log(f"   -> Auto TV Collision Guard: {out_n} moved to quarantine/tv_review/", max_lines)
                continue
            saved = _move_no_overwrite(fpath, s_dir, out_n)
            log_rename_event("TV_AUTO_ORGANIZED", fname, f"finished/{safe_show}/Season {det_s:02d}/{saved}", f"Auto S{det_s:02d}E{ep_num:02d}")
            log(f"   -> Auto TV Organized: finished/{safe_show}/Season {det_s:02d}/{saved}", max_lines)
