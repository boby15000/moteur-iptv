"""Enrichissement TMDB : titre, synopsis, âge (classification française), acteurs,
réalisateur, genres, affiches ; épisodes des séries à la demande."""
import json
import logging
import re
import threading
import time

import httpx

from . import cache, config, db, rules, settings

log = logging.getLogger("moteur.tmdb")

API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p"
RETRY_DAYS = 30

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS tmdb (
    type       TEXT NOT NULL,        -- vod | series
    id         TEXT NOT NULL,        -- id fournisseur
    tmdb_id    INTEGER,
    data       TEXT,                 -- fiche simplifiée (JSON)
    fetched_at INTEGER NOT NULL,
    PRIMARY KEY (type, id)
);
CREATE TABLE IF NOT EXISTS tmdb_season (
    tv_id      INTEGER NOT NULL,
    season     INTEGER NOT NULL,
    data       TEXT NOT NULL,
    fetched_at INTEGER NOT NULL,
    PRIMARY KEY (tv_id, season)
);
"""


def init() -> None:
    with db.session() as conn:
        conn.executescript(SCHEMA)


def enabled() -> bool:
    return bool(config.TMDB_API_KEY)


# ---------------------------------------------------------------- requêtes

def _client() -> httpx.Client:
    key = config.TMDB_API_KEY
    if len(key) > 40:  # jeton « v4 » (lecture)
        return httpx.Client(timeout=20, headers={"Authorization": f"Bearer {key}"})
    return httpx.Client(timeout=20, params={"api_key": key})


def _get(c: httpx.Client, path: str, **params):
    for attempt in range(3):
        r = c.get(f"{API}{path}", params=params)
        if r.status_code == 429:
            time.sleep(2 + attempt * 2)
            continue
        if r.status_code == 404:
            return None
        r.raise_for_status()
        time.sleep(0.05)
        return r.json()
    return None


# ---------------------------------------------------------------- titres

NOISE = re.compile(
    r"\b(VF|VFF|VFQ|VOSTFR|MULTI|TRUEFRENCH|FRENCH|SUBFRENCH|DOLBY|ATMOS|IMAX|REMUX|BLURAY|WEB(-?DL)?|"
    r"UHD|FHD|HD|SD|4K|HEVC|H\.?26[45]|HDR|10BIT|1080P|720P|2160P)\b",
    re.I,
)


def clean_title(name: str) -> tuple[str, str | None]:
    s = rules.PREFIX.sub("", name or "")
    year = None
    m = re.search(r"[\(\[]?\b(19[0-9]{2}|20[0-9]{2})\b[\)\]]?", s)
    if m:
        year = m.group(1)
        s = s[: m.start()] + " " + s[m.end():]
    s = re.sub(r"[\[\(].*?[\]\)]", " ", s)
    s = NOISE.sub(" ", s)
    s = re.sub(r"\bS\d{1,2}(E\d{1,3})?\b.*$", " ", s, flags=re.I)  # « S01E02 ... »
    s = re.sub(r"[._|]+", " ", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" -:")
    return s, year


def _img(path: str | None, size: str = "w500") -> str:
    return f"{IMG}/{size}{path}" if path else ""


# ---------------------------------------------------------------- fiches

def _movie(c, tmdb_id: int) -> dict | None:
    d = _get(c, f"/movie/{tmdb_id}", language="fr-FR", append_to_response="credits,release_dates")
    if not d:
        return None
    age = ""
    for r in (d.get("release_dates") or {}).get("results", []):
        if r.get("iso_3166_1") == "FR":
            age = next((x["certification"] for x in r.get("release_dates", []) if x.get("certification")), "")
    credits = d.get("credits") or {}
    return {
        "tmdb_id": d["id"],
        "title": d.get("title") or d.get("original_title"),
        "original_title": d.get("original_title"),
        "year": (d.get("release_date") or "")[:4],
        "release_date": d.get("release_date") or "",
        "plot": d.get("overview") or "",
        "genres": [g["name"] for g in d.get("genres") or []],
        "cast": [a["name"] for a in (credits.get("cast") or [])[:6]],
        "director": [p["name"] for p in credits.get("crew") or [] if p.get("job") == "Director"],
        "age": age,
        "rating": round(d.get("vote_average") or 0, 1),
        "runtime": d.get("runtime") or 0,
        "collection": (
            {"id": d["belongs_to_collection"]["id"], "name": d["belongs_to_collection"]["name"]}
            if d.get("belongs_to_collection") else None
        ),
        "poster": _img(d.get("poster_path")),
        "backdrop": _img(d.get("backdrop_path"), "w1280"),
    }


def _tv(c, tmdb_id: int) -> dict | None:
    d = _get(c, f"/tv/{tmdb_id}", language="fr-FR", append_to_response="credits,content_ratings")
    if not d:
        return None
    age = next(
        (r.get("rating", "") for r in (d.get("content_ratings") or {}).get("results", [])
         if r.get("iso_3166_1") == "FR"),
        "",
    )
    credits = d.get("credits") or {}
    return {
        "tmdb_id": d["id"],
        "title": d.get("name") or d.get("original_name"),
        "original_title": d.get("original_name"),
        "year": (d.get("first_air_date") or "")[:4],
        "release_date": d.get("first_air_date") or "",
        "plot": d.get("overview") or "",
        "genres": [g["name"] for g in d.get("genres") or []],
        "cast": [a["name"] for a in (credits.get("cast") or [])[:6]],
        "director": [p["name"] for p in d.get("created_by") or []],
        "age": age,
        "rating": round(d.get("vote_average") or 0, 1),
        "poster": _img(d.get("poster_path")),
        "backdrop": _img(d.get("backdrop_path"), "w1280"),
        "seasons": {
            str(s["season_number"]): {
                "name": s.get("name") or f"Saison {s['season_number']}",
                "plot": s.get("overview") or "",
                "cover": _img(s.get("poster_path")),
                "air_date": s.get("air_date") or "",
                "episode_count": s.get("episode_count") or 0,
            }
            for s in d.get("seasons") or []
        },
    }


ARTICLE = re.compile(r"^(l['’]\s*|(the|le|la|les|un|une)\s+)", re.I)
MIN_VOTES = 200  # pour remplacer un numéro du fournisseur, le bon film doit être connu


def _key(title: str | None) -> str:
    return re.sub(r"[\W_]+", "", rules.strip_accents(ARTICLE.sub("", (title or "").strip())).lower())


def _near(a: str | None, b: str | None) -> bool:
    return bool(a and b) and abs(int(a) - int(b)) <= 1


def _year(raw: dict, year: str | None) -> str | None:
    """Année du nom, sinon celle donnée par le fournisseur."""
    if year:
        return year
    m = re.match(r"(19|20)\d{2}", str(raw.get("year") or raw.get("releaseDate") or raw.get("release_date") or ""))
    return m.group(0) if m else None


def _coherent(t: dict, title: str, year: str | None) -> bool:
    """La fiche correspond-elle au nom du fournisseur ? (« Jumanji » n'est pas « Jumanji : Bienvenue dans la jungle »)"""
    if year and t.get("year"):
        return _near(year, t["year"])
    return _key(title) in (_key(t.get("title")), _key(t.get("original_title")))


def _exact(results: list, title: str, year: str | None) -> dict | None:
    """Résultat portant exactement ce titre (et sorti la bonne année si on la connaît)."""
    for x in results:
        names = (x.get("title"), x.get("original_title"), x.get("name"), x.get("original_name"))
        date = (x.get("release_date") or x.get("first_air_date") or "")[:4]
        if _key(title) and _key(title) in [_key(n) for n in names if n] and (not year or _near(year, date)):
            return x
    return None


def _better(c, kind: str, title: str, year: str | None) -> int | None:
    """Vraie fiche quand le numéro donné par le fournisseur ne colle pas au nom ; None dans le doute."""
    res = _get(c, "/search/movie" if kind == "vod" else "/search/tv",
               query=title, language="fr-FR", include_adult="false")
    x = _exact((res or {}).get("results") or [], title, year)
    return x["id"] if x and (x.get("vote_count") or 0) >= MIN_VOTES else None


def _search(c, kind: str, title: str, year: str | None) -> int | None:
    path = "/search/movie" if kind == "vod" else "/search/tv"
    year_key = "year" if kind == "vod" else "first_air_date_year"
    for params in ({year_key: year} if year else None, {}):
        if params is None:
            continue
        res = _get(c, path, query=title, language="fr-FR", include_adult="false", **params)
        results = (res or {}).get("results") or []
        if results:
            return (_exact(results, title, year) or _exact(results, title, None) or results[0])["id"]
    return None


def _lookup(c, kind: str, raw: dict, name: str, sid: str = "") -> dict | None:
    forced = settings.tmdb_override(kind, sid)
    tmdb_id = forced or raw.get("tmdb") or raw.get("tmdb_id")
    try:
        tmdb_id = int(tmdb_id) if tmdb_id else None
    except (TypeError, ValueError):
        tmdb_id = None
    fetch = _movie if kind == "vod" else _tv
    title, year = clean_title(name)
    year = _year(raw, year)
    if not tmdb_id:
        tmdb_id = _search(c, kind, title, year) if title else None
        return fetch(c, tmdb_id) if tmdb_id else None
    data = fetch(c, tmdb_id)
    if forced or not title or (data and _coherent(data, title, year)):
        return data
    other = _better(c, kind, title, year)
    return (fetch(c, other) if other and other != tmdb_id else None) or data


def _suspects(conn) -> list:
    """Fiches déjà enregistrées qui ne collent pas au nom du fournisseur : revérifiées une seule fois."""
    out = []
    for r in conn.execute(
        "SELECT s.type, s.id, s.name, s.raw, t.data FROM streams s "
        "JOIN categories c ON c.type = s.type AND c.id = s.category_id "
        "JOIN tmdb t ON t.type = s.type AND t.id = s.id "
        "WHERE s.type IN ('vod', 'series') AND s.keep = 1 AND c.name NOT LIKE '%replay%' "
        "AND t.data IS NOT NULL AND t.data NOT LIKE '%\"verif\"%'"
    ):
        if settings.tmdb_override(r["type"], r["id"]):
            continue
        title, year = clean_title(r["name"])
        if title and not _coherent(json.loads(r["data"]), title, _year(json.loads(r["raw"]), year)):
            out.append(r)
    return out


# ---------------------------------------------------------------- tâche

def run(limit: int | None = None) -> dict:
    if not enabled():
        return {"status": "TMDB_API_KEY absente"}
    if not _lock.acquire(blocking=False):
        return {"status": "déjà en cours"}
    found = missing = 0
    try:
        retry = int(time.time()) - RETRY_DAYS * 86400
        with db.session() as conn:
            rows = conn.execute(
                "SELECT s.type, s.id, s.name, s.raw FROM streams s "
                "JOIN categories c ON c.type = s.type AND c.id = s.category_id "
                "LEFT JOIN tmdb t ON t.type = s.type AND t.id = s.id "
                "WHERE s.type IN ('vod', 'series') AND s.keep = 1 "
                "AND c.name NOT LIKE '%replay%' "
                "AND (t.id IS NULL OR (t.tmdb_id IS NULL AND t.fetched_at < ?) "
                "  OR (s.type = 'vod' AND t.data IS NOT NULL AND t.data NOT LIKE '%\"collection\"%')) "
                "ORDER BY s.first_seen DESC" + (" LIMIT ?" if limit else ""),
                (retry, limit) if limit else (retry,),
            ).fetchall()
            if not limit:
                seen = {(r["type"], r["id"]) for r in rows}
                rows += [r for r in _suspects(conn) if (r["type"], r["id"]) not in seen]

        with _client() as c:
            for i, r in enumerate(rows, 1):
                try:
                    data = _lookup(c, r["type"], json.loads(r["raw"]), r["name"], r["id"])
                except Exception as e:
                    log.warning("TMDB %s %s : %s", r["type"], r["name"], e)
                    continue
                if data:
                    data["verif"] = 1
                with db.session() as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO tmdb (type, id, tmdb_id, data, fetched_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (r["type"], r["id"], data["tmdb_id"] if data else None,
                         json.dumps(data, ensure_ascii=False) if data else None, int(time.time())),
                    )
                found += bool(data)
                missing += not data
                if i % 500 == 0:
                    log.info("TMDB : %d/%d traités", i, len(rows))
                    cache.rebuild()
            _refresh_trending(c)
    finally:
        _lock.release()
    cache.rebuild()
    return {"trouvés": found, "introuvables": missing}


def _refresh_trending(c) -> None:
    """Ce qui est populaire cette semaine (3 pages = 60 titres par type)."""
    for kind, path in (("vod", "/trending/movie/week"), ("series", "/trending/tv/week")):
        ids = []
        for page in (1, 2, 3):
            res = _get(c, path, language="fr-FR", page=page) or {}
            ids += [str(x["id"]) for x in res.get("results") or []]
        if ids:
            with db.session() as conn:
                db.set_meta(conn, f"trending_{kind}", json.dumps(ids))


def trending(kind: str) -> list[str]:
    return json.loads(db.get_meta(f"trending_{kind}", "[]") or "[]")


def fix(kind: str, sid: str, tmdb_id: int) -> dict | None:
    """Correction manuelle : force la fiche TMDB d'un film ou d'une série."""
    force = dict(settings.get("tmdb_force", {}))
    force[f"{kind}:{sid}"] = int(tmdb_id)
    settings.put("tmdb_force", force)
    with _client() as c:
        data = _movie(c, int(tmdb_id)) if kind == "vod" else _tv(c, int(tmdb_id))
    with db.session() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO tmdb (type, id, tmdb_id, data, fetched_at) VALUES (?, ?, ?, ?, ?)",
            (kind, sid, data["tmdb_id"] if data else None,
             json.dumps(data, ensure_ascii=False) if data else None, int(time.time())),
        )
    cache.rebuild()
    return data


def load_all() -> dict[tuple, dict]:
    with db.session() as conn:
        return {
            (r["type"], r["id"]): json.loads(r["data"])
            for r in conn.execute("SELECT type, id, data FROM tmdb WHERE data IS NOT NULL")
        }


def stats() -> dict:
    with db.session() as conn:
        row = conn.execute(
            "SELECT SUM(tmdb_id IS NOT NULL) AS trouves, SUM(tmdb_id IS NULL) AS introuvables FROM tmdb"
        ).fetchone()
    return {k: row[k] or 0 for k in row.keys()}


# ---------------------------------------------------------------- fiches détaillées (à la demande)

def _fiche(kind: str, sid: str) -> dict | None:
    with db.session() as conn:
        row = conn.execute(
            "SELECT data FROM tmdb WHERE type = ? AND id = ? AND data IS NOT NULL", (kind, str(sid))
        ).fetchone()
    return json.loads(row["data"]) if row else None


def _apply_info(info: dict, t: dict) -> None:
    info["name"] = t["title"]
    info["o_name"] = t["original_title"]
    if t["plot"]:
        info["plot"] = info["description"] = t["plot"]
    info["cast"] = info["actors"] = ", ".join(t["cast"])
    info["director"] = ", ".join(t["director"])
    info["genre"] = ", ".join(t["genres"])
    info["releasedate"] = info["releaseDate"] = t["release_date"]
    info["rating"] = str(t["rating"])
    info["rating_5based"] = round(t["rating"] / 2, 1)
    info["age"] = info["mpaa_rating"] = t["age"]
    info["tmdb_id"] = info["tmdb"] = str(t["tmdb_id"])
    if t["poster"]:
        info["movie_image"] = info["cover_big"] = info["cover"] = t["poster"]
    if t["backdrop"]:
        info["backdrop_path"] = [t["backdrop"]]


def enrich_vod_info(vod_id: str, resp: dict) -> dict:
    t = _fiche("vod", vod_id)
    if t and isinstance(resp, dict):
        info = resp.get("info") if isinstance(resp.get("info"), dict) else {}
        _apply_info(info, t)
        if t.get("runtime") and not info.get("duration_secs"):
            info["duration_secs"] = t["runtime"] * 60
            info["duration"] = f"{t['runtime'] // 60:02d}:{t['runtime'] % 60:02d}:00"
        resp["info"] = info
    return resp


def _season(c, tv_id: int, season: int) -> dict:
    with db.session() as conn:
        row = conn.execute(
            "SELECT data FROM tmdb_season WHERE tv_id = ? AND season = ? AND fetched_at > ?",
            (tv_id, season, int(time.time()) - 7 * 86400),
        ).fetchone()
    if row:
        return json.loads(row["data"])
    d = _get(c, f"/tv/{tv_id}/season/{season}", language="fr-FR") or {}
    eps = {
        str(e["episode_number"]): {
            "title": e.get("name") or "",
            "plot": e.get("overview") or "",
            "image": _img(e.get("still_path"), "w300"),
            "air_date": e.get("air_date") or "",
            "rating": round(e.get("vote_average") or 0, 1),
            "runtime": e.get("runtime") or 0,
        }
        for e in d.get("episodes") or []
    }
    with db.session() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO tmdb_season (tv_id, season, data, fetched_at) VALUES (?, ?, ?, ?)",
            (tv_id, season, json.dumps(eps, ensure_ascii=False), int(time.time())),
        )
    return eps


def enrich_series_info(series_id: str, resp: dict) -> dict:
    t = _fiche("series", series_id)
    if not t or not isinstance(resp, dict):
        return resp

    info = resp.get("info") if isinstance(resp.get("info"), dict) else {}
    _apply_info(info, t)
    resp["info"] = info

    episodes = resp.get("episodes") or {}
    if isinstance(episodes, list):  # certains panels renvoient une liste de saisons
        episodes = {str(i + 1): s for i, s in enumerate(episodes)}

    with _client() as c:
        for season_key, eps in episodes.items():
            try:
                season = int(season_key)
            except ValueError:
                continue
            try:
                ref = _season(c, t["tmdb_id"], season)
            except Exception as e:
                log.warning("Saison %s de %s : %s", season, t["title"], e)
                continue
            for ep in eps or []:
                num = str(ep.get("episode_num") or "")
                e = ref.get(num)
                if not e:
                    continue
                label = f"S{season:02d}E{int(num):02d}"
                ep["title"] = f"{label} - {e['title']}" if e["title"] else label
                ep_info = ep.get("info") if isinstance(ep.get("info"), dict) else {}
                if e["plot"]:
                    ep_info["plot"] = e["plot"]
                if e["image"]:
                    ep_info["movie_image"] = e["image"]
                if e["air_date"]:
                    ep_info["releasedate"] = e["air_date"]
                if e["rating"]:
                    ep_info["rating"] = e["rating"]
                ep["info"] = ep_info
    resp["episodes"] = episodes

    seasons = resp.get("seasons") if isinstance(resp.get("seasons"), list) else []
    by_num = {str(s.get("season_number")): s for s in seasons if isinstance(s, dict)}
    for num in episodes:
        ref = t.get("seasons", {}).get(num)
        if not ref:
            continue
        s = by_num.get(num) or {"season_number": int(num) if num.isdigit() else num}
        s.update({
            "name": ref["name"], "overview": ref["plot"], "air_date": ref["air_date"],
            "episode_count": len(episodes[num] or []),
        })
        if ref["cover"]:
            s["cover"] = s["cover_big"] = ref["cover"]
        by_num[num] = s
    resp["seasons"] = sorted(by_num.values(), key=lambda s: int(s["season_number"]) if str(s["season_number"]).isdigit() else 0)
    return resp
