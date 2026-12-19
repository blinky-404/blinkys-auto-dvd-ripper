import time
"""TMDB, OMDb, TVmaze, and MusicBrainz metadata search & runtime matching."""
import os
import re
import json
import subprocess
import urllib.request
import urllib.parse
from platform_utils import MEDIA_DIR, log

TMDB_BASE = "https:" + "//api.themoviedb.org/3/"
TVMAZE_BASE = "https:" + "//api.tvmaze.com/singlesearch/shows?q="
MB_BASE = "https:" + "//musicbrainz.org" + "/ws/2/release/?query="

GENERIC_DISC_NAMES = {
    "dvd", "dvd_video", "video_ts", "bdmv", "disc", "disc1", "disc2",
    "disk", "untitled", "unknown", "unidentified", "volume", "movie",
    "video", "main", "to_organize", "ai_hold",
}


def clean_disc_name(filename):
    base = re.sub(r"(?:\[(?:tv|movie)\]|_AI_HOLD)\s*", "", os.path.splitext(filename)[0], flags=re.I)
    base = re.sub(r"[-_](title|t)\d+$", "", base, flags=re.I)
    base = re.sub(r"^[A-Z]\d+_", "", base)
    base = re.sub(r"[-_][a-zA-Z0-9]{6}$", "", base)
    return re.sub(r"[._-]+", " ", base).strip()


def is_generic_name(name):
    cleaned = re.sub(r"[\s_-]+", "_", (name or "").strip().lower()).strip("_")
    return (
        not cleaned
        or cleaned in GENERIC_DISC_NAMES
        or bool(re.fullmatch(r"(disc|disk|dvd|title|track|volume)_?\d*", cleaned))
    )


def resolve_source_title(fpath, fname):
    stem, _ = os.path.splitext(fname)
    if re.search(r"\s-\sS\d{1,2}(?:D\d{1,2}|E\d{1,3})", stem, re.I):
        return stem
    parent = os.path.basename(os.path.dirname(fpath))
    if not is_generic_name(parent) and not re.fullmatch(r"season\s*\d+", parent.strip(), re.I):
        return parent
    raw_root = os.path.join(MEDIA_DIR, "raw")
    for r, _, r_files in os.walk(raw_root):
        if f"{stem}.mkv" in r_files and os.path.abspath(r) != os.path.abspath(raw_root):
            raw_folder = os.path.basename(r)
            if re.fullmatch(r"season\s*\d+", raw_folder.strip(), re.I):
                raw_folder = os.path.basename(os.path.dirname(r))
            if not is_generic_name(raw_folder):
                return raw_folder
    return stem


def extract_search_query(raw_title):
    q = re.sub(
        r"(\s*\(\d{4}\))|\s*\(Unmatched\)|_AI_HOLD|_SHORT_\d+m|"
        r"\b(special|director.?s|extended|unrated|widescreen|fullscreen|"
        r"collector.?s|anniversary|remastered|deluxe|theatrical|blu-?ray|dvd)"
        r"\s*(edition|cut|version)?\b|\bt\d+\b|\b[A-Z]\d+\b",
        "",
        clean_disc_name(raw_title),
        flags=re.I,
    ).strip()
    if " - " in raw_title:
        p_left, p_right = [x.strip() for x in raw_title.split(" - ", 1)]
        n_left = re.sub(r"[^a-z0-9]", "", p_left.lower())
        n_right = re.sub(r"[^a-z0-9]", "", p_right.lower())
        if n_left and n_right.startswith(n_left):
            q = re.sub(
                r"(?i)[-_\s]*(?:[A-Z]\d+_)?[tT]\d+$", "", p_right
            ).replace("_", " ").strip()
    q = re.sub(r"(?i)\b(title|disc|disk|track|part)\s*\d+$", "", q).strip()
    q = re.sub(r"([A-Za-z]{4,})(?:43|169|[0-9]{1,3})", r"\1", q)
    if len(q) <= 3 or q.lower() in {
        "unidentified", "unknown", "untitled", "disc", "dvd", "movie", "video", "main"
    }:
        return ""
    return re.sub(r"\s+", " ", q).strip()


def _http_get_json(url, headers=None, timeout=10):
    cmd = ["curl", "-sS", "--max-time", str(timeout)]
    for k, v in (headers or {}).items():
        cmd += ["-H", f"{k}: {v}"]
    cmd.append(url)
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def _tmdb_runtime_mins(media_type, item_id, token):
    try:
        u = f"{TMDB_BASE}/{media_type}/{item_id}"
        hdrs = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        d = _http_get_json(u, hdrs, 8)
        if media_type == "movie":
            return int(d.get("runtime") or 0)
        eps = d.get("episode_run_time") or []
        return int(eps[0]) if eps else 0
    except Exception:
        return 0


def get_tmdb_runtime(title, year=None, token=None):
    if not token or not title:
        return None
    clean_t = re.sub(r"\s*\(\d{4}\)", "", str(title)).strip()
    url = (
        f"{TMDB_BASE}/search/movie"
        f"?include_adult=false&language=en-US&query={urllib.parse.quote(clean_t)}"
    )
    if year:
        url += f"&year={urllib.parse.quote(str(year))}"
    try:
        hdrs = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        res = _http_get_json(url, hdrs, 8).get("results", [])
        if not res:
            return None
        mid = res[0].get("id")
        if not mid:
            return None
        rt = _tmdb_runtime_mins("movie", mid, token)
        return rt if rt > 0 else None
    except Exception:
        return None


def lookup_tmdb(query, token, duration_mins=0):
    if not token:
        return None
    is_tv = bool(re.search(r"(?i)\b(s\d{1,2}e\d{1,2}|season\s*\d+|disc\s*\d+)\b", query))
    endpoint = "tv" if is_tv else ("movie" if duration_mins >= 65 else "multi")
    url = (
        f"{TMDB_BASE}/search/{endpoint}"
        f"?include_adult=false&language=en-US&query={urllib.parse.quote(query)}"
    )
    hdrs = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    try:
        raw_res = _http_get_json(url, hdrs, 10).get("results", [])
        for r in raw_res:
            r.setdefault("media_type", endpoint if endpoint in ("movie", "tv") else "movie")
        cands = [r for r in raw_res if r.get("media_type") in ("movie", "tv")][:10]
        if not cands:
            return None
        q_norm = re.sub(r"[^a-z0-9 ]", "", query.lower()).strip()

        def score(r):
            s = float(r.get("popularity") or 0)
            ct = re.sub(r"[^a-z0-9 ]", "", (r.get("title") or r.get("name") or "").lower()).strip()
            if ct == q_norm:
                s += 250.0
            elif ct.startswith(q_norm):
                s += 80.0
            s += 100.0 if r.get("original_language") == "en" else -50.0
            if int(r.get("vote_count") or 0) >= 20:
                s += 40.0
            if r.get("media_type") == "movie" and duration_mins >= 65 and not is_tv:
                s += 80.0
            return s

        cands.sort(key=score, reverse=True)
        valid_matches = []
        q_tight = re.sub(r"[^a-z0-9]", "", query.lower())
        for r in cands:
            mtype = r.get("media_type")
            if mtype == "tv" and duration_mins >= 65 and not is_tv:
                continue
            mid = r.get("id")
            title = r.get("title") or r.get("name")
            date = r.get("release_date") or r.get("first_air_date") or ""
            yr = date[:4] if len(date) >= 4 else ""
            exact_title = re.sub(r"[^a-z0-9]", "", title.lower()) == q_tight
            rt = 0
            if duration_mins > 0 and mid:
                rt = _tmdb_runtime_mins(mtype, mid, token)
                max_diff = 14 if exact_title else 4
                if rt > 0 and abs(rt - duration_mins) > max_diff:
                    log(f"   -> TMDB candidate rejected by runtime guard: {title} ({yr}) is {rt}m vs disc {duration_mins}m")
                    continue
            lbl = f"{title} ({yr})" if yr else title
            rt_diff = abs(rt - duration_mins) if (rt > 0 and duration_mins > 0) else 999
            valid_matches.append({"label": lbl, "exact": exact_title, "rt": rt, "rt_diff": rt_diff, "score": score(r), "overview": r.get("overview") or ""})
        if valid_matches:
            valid_matches.sort(key=lambda m: (m["exact"], -m["rt_diff"], m["score"]), reverse=True)
            return _ai_pick_tmdb_candidate(query, duration_mins, valid_matches)
    except Exception as e:
        log(f"   -> TMDB lookup error: {e}")
    return None


def _ai_pick_tmdb_candidate(query, duration_mins, valid_matches):
    if len(valid_matches) < 2:
        return valid_matches[0]["label"]
    try:
        hb_busy = any("HandBrakeCLI" in open(f"/proc/{p}/comm").read() for p in os.listdir("/proc") if p.isdigit() and os.path.exists(f"/proc/{p}/comm"))
        if hb_busy:
            return valid_matches[0]["label"]
        from platform_utils import read_conf
        cfg = read_conf()
        ollama_url = cfg.get("OLLAMA_URL", "http://ollama:11434").rstrip("/")
        model = cfg.get("AI_TEXT_MODEL", "gemma3:4b")
        options_txt = "\n".join(
            f"{idx+1}. {m['label']} (runtime: {m['rt']}m) - {m['overview'][:140]}"
            for idx, m in enumerate(valid_matches[:5])
        )
        prompt = (
            f"Disc label: '{query}' | Disc runtime: {duration_mins:.1f} minutes.\n"
            f"Which TMDB movie below is the best match? Reply ONLY with the single option number (1-{min(5, len(valid_matches))}).\n"
            f"{options_txt}"
        )
        payload = json.dumps({"model": model, "prompt": prompt, "stream": False, "options": {"temperature": 0.0, "num_predict": 8}}).encode()
        req = urllib.request.Request(f"{ollama_url}/api/generate", data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            ans = json.loads(resp.read().decode()).get("response", "").strip()
        m_num = re.search(r"\b([1-5])\b", ans)
        if m_num:
            pick = int(m_num.group(1)) - 1
            if 0 <= pick < min(5, len(valid_matches)):
                chosen = valid_matches[pick]["label"]
                log(f"   -> AI TMDB tie-breaker picked #{pick+1}: {chosen} (from {len(valid_matches)} runtime matches)")
                return chosen
    except Exception as e:
        log(f"   -> AI TMDB tie-breaker skipped ({e}); using top ranked match")
    return valid_matches[0]["label"]

def lookup_tvmaze(query):
    url = f"{TVMAZE_BASE}{urllib.parse.quote(query)}"
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode())
            name = data.get("name")
            yr = (data.get("premiered") or "")[:4]
            if name:
                return f"{name} ({yr})" if yr else name
    except Exception:
        pass
    return None


def lookup_musicbrainz(query):
    url = f"{MB_BASE}{urllib.parse.quote(query)}&fmt=json&limit=1"
    req = urllib.request.Request(url, headers={"User-Agent": "BlinkysAutoDVDRipper/2.3 (blinky-404)"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            rels = json.loads(resp.read().decode()).get("releases", [])
            if rels:
                rel = rels[0]
                title = rel.get("title", "")
                artist = (rel.get("artist-credit") or [{}])[0].get("name", "")
                yr = (rel.get("date") or "")[:4]
                label = f"{artist} - {title}" if artist else title
                return f"{label} ({yr})" if yr else label
    except Exception:
        pass
    return None


def query_database(query, duration_mins=0, cfg=None):
    cfg = cfg or {}
    db = cfg.get("PRIMARY_DB", "tmdb")
    token = cfg.get("TMDB_TOKEN", "")
    if db == "tmdb":
        res = lookup_tmdb(query, token, duration_mins)
        if not res and token:
            url = (
                f"{TMDB_BASE}/search/movie"
                f"?include_adult=false&language=en-US&query={urllib.parse.quote(query)}"
            )
            hdrs = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            try:
                hits = _http_get_json(url, hdrs, 8).get("results", [])
                q_norm = re.sub(r"[^a-z0-9]", "", query.lower())
                for h in hits[:5]:
                    t_norm = re.sub(r"[^a-z0-9]", "", (h.get("title") or "").lower())
                    if q_norm and (t_norm == q_norm or t_norm.startswith(q_norm)):
                        rt = _tmdb_runtime_mins("movie", h.get("id"), token)
                        if rt and duration_mins and abs(rt - duration_mins) <= 4.0:
                            yr = (h.get("release_date") or "")[:4]
                            return f"{h.get('title')} ({yr})" if yr else h.get("title")
            except Exception:
                pass
        return res
    if db == "tvmaze":
        return lookup_tvmaze(query) if (duration_mins < 65 or re.search(r"(?i)s\d{1,2}e\d{1,2}", query)) else None
    if db == "musicbrainz":
        return lookup_musicbrainz(query)
    return None

def _tmdb_auth(url, token):
    t = (token or "").strip()
    if not t:
        return url, {}
    if len(t) < 60 and "." not in t:
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}api_key={urllib.parse.quote(t)}", {"Accept": "application/json"}
    return url, {"Authorization": f"Bearer {t}", "Accept": "application/json"}


def search_tmdb_movie_candidates(queries, cfg, limit=6):
    token = (cfg.get("TMDB_TOKEN", "") or cfg.get("TMDB_API_KEY", "")).strip()
    if not token:
        return []
    seen = {}
    for q in queries:
        q = (q or "").strip()
        if not q or is_generic_name(q):
            continue
        ym = re.search(r"\((\d{4})\)", q)
        yr = ym.group(1) if ym else None
        clean_q = re.sub(r"\s*\(\d{4}\)", "", q).strip()
        u = f"{TMDB_BASE}search/movie?query={urllib.parse.quote(clean_q)}&include_adult=false"
        if yr:
            u += f"&year={yr}"
        try:
            u_auth, hdrs = _tmdb_auth(u, token)
            res = _http_get_json(u_auth, hdrs).get("results", [])
            res.sort(key=lambda x: (x.get("vote_count") or 0, x.get("popularity") or 0), reverse=True)
            for r in res[:10]:
                mid = r.get("id")
                if mid and mid not in seen:
                    seen[mid] = r
        except Exception:
            pass
    cands = []
    for mid, r in list(seen.items())[:limit]:
        rt = None
        countries = r.get("origin_country") or []
        try:
            du, dh = _tmdb_auth(f"{TMDB_BASE}movie/{mid}", token)
            det = _http_get_json(du, dh)
            rt = int(det.get("runtime") or 0) or None
            if not countries:
                countries = [c.get("iso_3166_1") for c in (det.get("production_countries") or []) if c.get("iso_3166_1")]
        except Exception:
            pass
        title = (r.get("title") or r.get("original_title") or "").strip()
        ry = (r.get("release_date") or "")[:4]
        cands.append({
            "id": mid,
            "title": title,
            "year": ry,
            "formatted": re.sub(r"\s+", " ", re.sub(r'[*?"<>|\\/]', "", (f"{title} ({ry})" if ry else title).replace(":", " -"))).strip(),
            "runtime": rt,
            "countries": countries,
            "lang": r.get("original_language", ""),
            "vote_count": int(r.get("vote_count") or 0), "overview": (r.get("overview") or "")[:220],
        })
    return cands


OLLAMA_URL = "http:" + "//127.0.0.1:11434"

def _ensure_ollama_running(obin):
    from platform_utils import SYSTEM_DIR
    env = dict(os.environ, OLLAMA_MODELS=os.path.join(SYSTEM_DIR, "ollama/models"), OLLAMA_HOST="127.0.0.1:11434")
    try:
        urllib.request.urlopen(f"{OLLAMA_URL}/", timeout=1)
        return True
    except Exception:
        pass
    if not os.path.exists(obin):
        return False
    try:
        subprocess.Popen([obin, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(15):
            time.sleep(0.5)
            try:
                urllib.request.urlopen(f"{OLLAMA_URL}/", timeout=1)
                return True
            except Exception:
                pass
    except Exception:
        pass
    return False

def _ollama_text_prompt(obin, model, prompt, timeout=90):
    if not _ensure_ollama_running(obin) or not model:
        return ""
    try:
        payload = json.dumps({"model": model, "prompt": prompt, "stream": False, "keep_alive": "5m", "options": {"num_predict": 48, "num_ctx": 1024, "temperature": 0.1}}).encode()
        req = urllib.request.Request(f"{OLLAMA_URL}/api/generate", data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return (json.loads(resp.read().decode()).get("response") or "").strip()
    except Exception:
        return ""

def _pick_text_ollama_model(obin, cfg):
    m = cfg.get("LOCAL_AI_MODEL", "").strip()
    if m and not any(v in m.lower() for v in ("moondream", "llava", "bakllava")):
        return m
    from platform_utils import SYSTEM_DIR
    mdir = os.path.join(SYSTEM_DIR, "ollama/models/manifests/registry.ollama.ai/library")
    if os.path.isdir(mdir):
        for name in sorted(os.listdir(mdir)):
            if not any(v in name.lower() for v in ("moondream", "llava", "bakllava")):
                tags = os.listdir(os.path.join(mdir, name))
                return f"{name}:{tags[0]}" if tags else name
    return m

def ai_clean_movie_label(raw_label, cfg):
    if cfg.get("AI_PROVIDER", "none") == "none":
        return ""
    from platform_utils import SYSTEM_DIR
    obin = os.path.join(SYSTEM_DIR, "ollama/bin/ollama")
    model = _pick_text_ollama_model(obin, cfg)
    if not model:
        return ""
    cleaned = re.sub(r"\[(?:tv|movie)\]|_AI_HOLD", " ", raw_label, flags=re.I)
    cleaned = re.sub(r"[-_\s]*[A-Z]\d+_t\d+", " ", cleaned, flags=re.I)
    cleaned = re.sub(r"[_-]+", " ", cleaned).strip()
    prompt = (
        "Extract the clean official movie title ONLY if it is clearly recognizable from this DVD disc label. "
        "If the label is a cryptic studio code, serial number, or unreadable gibberish, reply ONLY with UNKNOWN. "
        f"Reply ONLY with the movie title or UNKNOWN. Label: '{cleaned}'"
    )
    raw_ans = _ollama_text_prompt(obin, model, prompt, timeout=90)
    ans = raw_ans.splitlines()[0] if raw_ans else ""
    ans = ans.strip(chr(34) + chr(39)).strip()
    if ans and ans.upper() != "UNKNOWN" and len(re.sub(r"[^A-Za-z0-9]", "", ans)) >= 2 and len(ans) < 90:
        return ans
    return ""

def _label_fits_title(raw_label, title):
    lbl = re.sub(r"\[(?:tv|movie)\]|_AI_HOLD", " ", raw_label or "", flags=re.I)
    lbl = re.sub(r"[-_\s]*[A-Z]\d+_t\d+", " ", lbl, flags=re.I)
    lbl = re.sub(r"[_\s]*#[0-9A-Fa-f]{3,6}$", "", lbl).strip()
    a_lbl = re.sub(r"[^a-z0-9]", "", lbl.lower())
    a_tit = re.sub(r"[^a-z0-9]", "", (title or "").lower())
    if not a_lbl or not a_tit:
        return False
    it = iter(a_tit)
    if len(a_lbl) >= 4 and all(ch in it for ch in a_lbl):
        return True
    stop = {"the", "a", "an", "of", "and", "in", "to", "for", "on", "at", "dvd", "disc", "disk", "video", "movie", "feature", "main", "ws", "fs", "ac", "ac3", "dts", "vanilla", "se", "ce", "unrated", "dc", "extended", "edition", "widescreen", "fullscreen"}
    toks = [t for t in re.findall(r"[a-z0-9]{2,}", lbl.lower()) if t not in stop]
    if not toks:
        return False
    hits = sum(1 for t in toks if t in a_tit or (t.isdigit() and len(t) == 1))
    return (hits / len(toks)) >= 0.6

def ai_pick_best_tmdb_candidate(raw_label, ai_title, actual_mins, cands, cfg):
    if not cands:
        return None, ""
    viable = []
    for c in cands:
        if not (_label_fits_title(raw_label, c.get('title', '')) or (ai_title and _label_fits_title(ai_title, c.get('title', '')))):
            continue
        rt = c.get("runtime")
        if actual_mins < 45 or rt is None or (-10.0 <= (actual_mins - rt) <= 25.0):
            viable.append(c)
    if not viable:
        return None, ""

    def _score(c):
        sc = 0
        if "US" in (c.get("countries") or []) or c.get("lang") == "en":
            sc += 30
        if (c.get("vote_count") or 0) >= 100:
            sc += 25
        elif (c.get("vote_count") or 0) == 0:
            sc -= 20
        rt = c.get("runtime")
        if rt and actual_mins >= 45:
            diff = actual_mins - rt
            if abs(diff) <= 12:
                sc += 25
            elif 12 < diff <= 25:
                sc += 15
        t_low = c["title"].lower()
        for q in (ai_title, raw_label):
            ql = re.sub(r"[^a-z0-9 ]", " ", (q or "").lower()).strip()
            if ql and (ql in t_low or t_low in ql):
                sc += 25
        return sc

    viable.sort(key=_score, reverse=True)
    if len(viable) == 1 or cfg.get("AI_PROVIDER", "none") == "none":
        best = viable[0]
        if _score(best) >= 35:
            rt_s = f"rt={best['runtime']}m~{actual_mins:.0f}m" if best.get("runtime") else "rt=n/a"
            return best["formatted"], f"TMDB({','.join(best.get('countries') or ['?'])}, {rt_s})"
        return None, ""

    from platform_utils import SYSTEM_DIR
    obin = os.path.join(SYSTEM_DIR, "ollama/bin/ollama")
    model = _pick_text_ollama_model(obin, cfg)
    if model:
        nl = chr(10)
        lines = []
        for idx, c in enumerate(viable, 1):
            ctry = ",".join(c.get("countries") or ["?"])
            rts = f"{c['runtime']}m" if c.get("runtime") else "unknown"
            lines.append(f"{idx}. {c['formatted']} | Origin:{ctry} | Runtime:{rts} | Plot:{c['overview']}")
        prompt = (
            f"Disc label: '{raw_label}' | Cleaned title: '{ai_title}' | Actual disc runtime: {actual_mins:.0f} mins.{nl}"
            "Pick the best matching TMDB movie number below. Prefer US/English releases over foreign titles, "
            "and allow up to +35 mins longer runtime for Extended/Director's Editions. Reply ONLY with the number (1-6) or 0 if none fit:" + nl
            + nl.join(lines)
        )
        raw_ans = _ollama_text_prompt(obin, model, prompt, timeout=90)
        m = re.search(r"\b([0-6])\b", raw_ans)
        if m:
            pick = int(m.group(1))
            if pick == 0:
                return None, ""
            if 1 <= pick <= len(viable):
                best = viable[pick - 1]
                rt_s = f"rt={best['runtime']}m~{actual_mins:.0f}m" if best.get("runtime") else "rt=n/a"
                return best["formatted"], f"TMDB+AI({','.join(best.get('countries') or ['?'])}, {rt_s})"
    best = viable[0]
    if _score(best) >= 40:
        rt_s = f"rt={best['runtime']}m~{actual_mins:.0f}m" if best.get("runtime") else "rt=n/a"
        return best["formatted"], f"TMDB({','.join(best.get('countries') or ['?'])}, {rt_s})"
    return None, ""
