"""Infos glanées sans rien demander au fournisseur :
- pistes audio lues dans les fiches que les applis ouvrent (get_vod_info / get_series_info) ;
- signalements des applis : vidéo qui ne se lance pas (2 échecs = retirée) ou qui marche (remise en service).
"""
import json
import logging
import threading
import time
from collections import deque

from . import cache, checker, db, health

log = logging.getLogger("moteur.signalements")

FAIL_LIMIT = 2              # échecs signalés avant de retirer une vidéo
MASS_WINDOW = 10 * 60       # beaucoup d'échecs sur des vidéos différentes en peu de temps = souci du fournisseur
MASS_LIMIT = 5

_lock = threading.Lock()
_recent_fails: deque = deque(maxlen=50)  # (horodatage, type:id)


# ---------------------------------------------------------------- pistes audio des fiches

def _audio_langs(info: dict) -> list[str]:
    a = info.get("audio") if isinstance(info, dict) else None
    tracks = a if isinstance(a, list) else [a] if isinstance(a, dict) else []
    out = []
    for t in tracks:
        if isinstance(t, dict):
            out.append(str((t.get("tags") or {}).get("language") or t.get("language") or "").lower())
    return out


def harvest(kind: str, sid: str, resp: dict) -> None:
    """Lit la langue des pistes audio dans une fiche du fournisseur (déjà demandée par l'appli)."""
    if not isinstance(resp, dict):
        return
    info = resp.get("info") if isinstance(resp.get("info"), dict) else {}
    langs = _audio_langs(info)
    if not langs and kind == "series":  # série : la fiche du 1er épisode
        eps = resp.get("episodes") or {}
        seasons = list(eps.values()) if isinstance(eps, dict) else eps
        for season in seasons:
            for ep in season or []:
                langs = _audio_langs(ep.get("info") or {})
                break
            if langs:
                break
    if not langs or not any(langs):
        return
    probe = checker._lang_from_tags(langs)
    with db.session() as conn:
        row = conn.execute("SELECT lang, probe_lang, audio FROM streams WHERE type = ? AND id = ?", (kind, sid)).fetchone()
        if not row or row["audio"] == json.dumps(langs):
            return
        conn.execute("UPDATE streams SET audio = ? WHERE type = ? AND id = ?", (json.dumps(langs), kind, sid))
        if row["lang"] == "unsure" and probe and row["probe_lang"] != probe:  # langue enfin connue
            conn.execute("UPDATE streams SET probe_lang = ? WHERE type = ? AND id = ?", (probe, kind, sid))
            db.recompute(conn, kind)
    cache.request_rebuild()


# ---------------------------------------------------------------- signalements des applis

def report(kind: str, sid: str, ok: bool) -> str:
    if kind not in ("live", "vod", "series"):
        return "ignoré"
    key = f"{kind}:{sid}"
    with db.session() as conn:
        row = conn.execute("SELECT status, fail_count FROM streams WHERE type = ? AND id = ?", (kind, sid)).fetchone()
        if not row:
            return "inconnu"
        if ok:
            if row["status"] == "dead" or row["fail_count"]:
                conn.execute("UPDATE streams SET status = 'ok', fail_count = 0, checked_at = ? WHERE type = ? AND id = ?",
                             (int(time.time()), kind, sid))
                if row["status"] == "dead":
                    db.recompute(conn, kind)
                    cache.request_rebuild()
            return "ok"

        # échec : rien n'est compté si le fournisseur bloque, ou si beaucoup de vidéos échouent en même temps
        if health.status()[0] in ("total", "partiel"):
            return "ignoré (fournisseur bloqué)"
        now = time.time()
        with _lock:
            _recent_fails.append((now, key))
            others = {k for t, k in _recent_fails if now - t < MASS_WINDOW and k != key}
        if len(others) >= MASS_LIMIT:
            log.info("Échecs en série (%d vidéos) : souci du fournisseur, rien n'est retiré", len(others) + 1)
            return "ignoré (échecs en série)"
        fails = row["fail_count"] + 1
        dead = fails >= FAIL_LIMIT
        conn.execute("UPDATE streams SET fail_count = ?, status = ?, checked_at = ? WHERE type = ? AND id = ?",
                     (fails, "dead" if dead else row["status"], int(now), kind, sid))
        if dead:
            db.recompute(conn, kind)
    if dead:
        log.info("Vidéo retirée après %d échecs signalés : %s", fails, key)
        cache.request_rebuild()
        return "retirée"
    return f"échec noté ({fails}/{FAIL_LIMIT})"
