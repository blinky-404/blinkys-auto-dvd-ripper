import os
import re
import json
import subprocess
import urllib.request
import urllib.parse
from platform_utils import MEDIA_DIR, log

TMDB_BASE = "https:" + "//api.themoviedb.org" + "/3"
TVMAZE_BASE = "https:" + "//://tvmaze.com" + "/singlesearch/shows?q="
MB_BASE = "https:" + "//musicbrainz.org" + "/ws/2/release/?query="

GENERIC_DISC_NAMES = {
    "dvd", "dvd_video", "video_ts", "bdmv", "disc", "disc1", "disc2",
    "disk", "untitled", "unknown", "unidentified", "volume", "movie",
    "video", "main", "to_organize", "ai_hold",
}


def clean_disc_name(filename):
    base = os.path.splitext(filename)[0]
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
    parent = os.path.basename(os.path.dirname(fpath))
    if not is_generic_name(parent):
        return parent
    raw_root = os.path.join(MEDIA_DIR, "raw")
    for r, _, r_files in os.walk(raw_root):
        if f"{stem}.mkv" in r_files and os.path.abspath(r) != os.path.abspath(raw_root):
            raw_folder = os.path.basename(r)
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
        for r in cands:
            mtype = r.get("media_type")
            if mtype == "tv" and duration_mins >= 65 and not is_tv:
                continue
            mid = r.get("id")
            title = r.get("title") or r.get("name")
            date = r.get("release_date") or r.get("first_air_date") or ""
            yr = date[:4] if len(date) >= 4 else ""
            if duration_mins > 0 and mid:
                rt = _tmdb_runtime_mins(mtype, mid, token)
                exact_title = re.sub(r"[^a-z0-9]", "", title.lower()) == re.sub(r"[^a-z0-9]", "", query.lower())
                max_diff = 14 if exact_title else 4
                if rt > 0 and abs(rt - duration_mins) > max_diff:
                    log(f"   -> TMDB candidate rejected by runtime guard: {title} ({yr}) is {rt}m vs disc {duration_mins}m")
                    continue
            return f"{title} ({yr})" if yr else title
    except Exception as e:
        log(f"   -> TMDB lookup error: {e}")
    return None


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
