"""Notes IMDb, Rotten Tomatoes, Letterboxd, Metacritic via MDBList (https://mdblist.com).

Offre gratuite : 1 000 demandes par jour. Le moteur s'arrête à DAILY_LIMIT et reprend le lendemain ;
chaque note est gardée 30 jours avant d'être rafraîchie.
"""
import datetime as dt
import json
import logging
import threading
import time

import httpx

from . import cache, config, db

log = logging.getLogger("moteur.mdblist")

API = "https://api.mdblist.com"
DAILY_LIMIT = 900
REFRESH_DAYS = 30

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS mdblist (
    type       TEXT NOT NULL,      -- vod | series
    tmdb_id    TEXT NOT NULL,
    data       TEXT,               -- {"imdb": 7.8, "imdb_votes": 123456, "rt": 91, ...} ou NULL si introuvable
    fetched_at INTEGER NOT NULL,
    PRIMARY KEY (type, tmdb_id)
);
"""

SOURCES = {"imdb": "imdb", "tomatoes": "rt", "letterboxd": "letterboxd", "metacritic": "metacritic"}


def init() -> None:
    with db.session() as conn:
        conn.executescript(SCHEMA)


def enabled() -> bool:
    return bool(config.MDBLIST_API_KEY)


def _used_today() -> int:
    day = dt.date.today().isoformat()
    raw = json.loads(db.get_meta("mdblist_quota", "{}") or "{}")
    return raw.get("n", 0) if raw.get("day") == day else 0


def _count(n: int) -> None:
    with db.session() as conn:
        db.set_meta(conn, "mdblist_quota", json.dumps({"day": dt.date.today().isoformat(), "n": n}))


def _parse(d: dict) -> dict:
    out: dict = {}
    for r in d.get("ratings") or []:
        key = SOURCES.get(str(r.get("source", "")).lower())
        val = r.get("value")
        if not key or val in (None, "", 0):
            continue
        try:
            out[key] = round(float(val), 1)
        except (TypeError, ValueError):
            continue
        if key == "imdb" and r.get("votes"):
            out["imdb_votes"] = int(r["votes"])
    if d.get("score"):
        out["score"] = d["score"]
    return out


def run(limit: int | None = None) -> dict:
    if not enabled():
        return {"status": "clé MDBList absente"}
    if not _lock.acquire(blocking=False):
        return {"status": "déjà en cours"}
    found = done = 0
    try:
        used = _used_today()
        budget = max(0, DAILY_LIMIT - used)
        if limit:
            budget = min(budget, limit)
        if not budget:
            return {"status": "quota du jour atteint"}
        old = int(time.time()) - REFRESH_DAYS * 86400
        with db.session() as conn:
            rows = conn.execute(
                "SELECT t.type, t.tmdb_id, MAX(s.first_seen) AS seen FROM tmdb t "
                "JOIN streams s ON s.type = t.type AND s.id = t.id AND s.keep = 1 "
                "LEFT JOIN mdblist m ON m.type = t.type AND m.tmdb_id = CAST(t.tmdb_id AS TEXT) "
                "WHERE t.tmdb_id IS NOT NULL AND (m.tmdb_id IS NULL OR m.fetched_at < ?) "
                "GROUP BY t.type, t.tmdb_id ORDER BY seen DESC LIMIT ?",
                (old, budget),
            ).fetchall()

        with httpx.Client(timeout=20) as c:
            for r in rows:
                kind = "movie" if r["type"] == "vod" else "show"
                try:
                    resp = c.get(f"{API}/tmdb/{kind}/{r['tmdb_id']}", params={"apikey": config.MDBLIST_API_KEY})
                except Exception as e:
                    log.warning("MDBList injoignable : %s", e)
                    break
                used += 1
                done += 1
                if resp.status_code == 429:
                    log.info("MDBList : quota atteint")
                    used = DAILY_LIMIT
                    break
                if resp.status_code in (401, 403):
                    log.warning("MDBList : clé refusée")
                    break
                data = _parse(resp.json()) if resp.status_code == 200 else {}
                with db.session() as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO mdblist (type, tmdb_id, data, fetched_at) VALUES (?, ?, ?, ?)",
                        (r["type"], str(r["tmdb_id"]), json.dumps(data) if data else None, int(time.time())),
                    )
                found += bool(data)
                time.sleep(0.2)
        _count(used)
    finally:
        _lock.release()
    if done:
        cache.rebuild()
    return {"notés": found, "demandes": done}


def load_all() -> dict[tuple, dict]:
    with db.session() as conn:
        return {
            (r["type"], r["tmdb_id"]): json.loads(r["data"])
            for r in conn.execute("SELECT type, tmdb_id, data FROM mdblist WHERE data IS NOT NULL")
        }


def stats() -> dict:
    with db.session() as conn:
        n = conn.execute("SELECT COUNT(*) FROM mdblist WHERE data IS NOT NULL").fetchone()[0]
    return {"notes": n, "aujourdhui": _used_today(), "quota": DAILY_LIMIT}
