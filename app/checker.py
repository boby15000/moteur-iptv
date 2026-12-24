"""Test des flux (ffprobe) et vérification de la langue (pistes audio puis Whisper).

- Un flux est déclaré mort après 2 échecs consécutifs (évite les coupures passagères).
- La langue n'est vérifiée que pour les contenus « douteux » (aucun indice dans le nom).
- Whisper n'est utilisé que pour les films et séries (pas le direct ni les radios).
"""
import datetime as dt
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import alerts, cache, config, db, health, provider, sync

log = logging.getLogger("moteur.check")

FR_TAGS = {"fr", "fre", "fra", "fr-fr", "french", "vf", "vff"}
IGNORED_TAGS = {"", "und", "unk", "unknown", "mul"}
BATCH = 25

_run_lock = threading.Lock()
_whisper_lock = threading.Lock()
_whisper = None


# ---------------------------------------------------------------- outils

def in_window() -> bool:
    h = dt.datetime.now().hour
    s, e = config.CHECK_START, config.CHECK_END
    return s <= h < e if s < e else (h >= s or h < e)


def _url(kind: str, sid: str, raw: dict) -> str | None:
    if kind == "live":
        return provider.stream_url("live", f"{sid}.ts")
    if kind == "vod":
        return provider.stream_url("movie", f"{sid}.{raw.get('container_extension') or 'mp4'}")

    # Série : on teste le premier épisode disponible
    info = provider.get("get_series_info", timeout=30, retries=False, series_id=sid) or {}
    episodes = info.get("episodes") or {}
    if isinstance(episodes, dict):
        keys = sorted(episodes, key=lambda k: int(k) if str(k).isdigit() else 9999)
        seasons = [episodes[k] for k in keys]
    else:
        seasons = episodes
    for season in seasons:
        for ep in season or []:
            ext = ep.get("container_extension") or "mp4"
            return provider.stream_url("series", f"{ep['id']}.{ext}")
    return None


class Blocked(Exception):
    """Le fournisseur refuse (limite de connexions, blocage) : on s'arrête, le flux n'est pas en cause."""


HTTP_CODE = re.compile(r"HTTP error\s*(\d{3})")
# 401/403 sur un seul flux : souvent un flux mort, pas un blocage du compte
TEST_BLOCK = health.BLOCK_CODES - {401, 403}


def _probe(url: str) -> list[str] | None:
    """Retourne les langues des pistes audio, ou None si le flux ne répond pas."""
    cmd = [
        "ffprobe", "-v", "warning",  # « warning » : le code HTTP exact (507, 458…) apparaît
        "-rw_timeout", "10000000",
        "-analyzeduration", "5000000", "-probesize", "5000000",
        "-show_entries", "stream=codec_type:stream_tags=language",
        "-of", "json", url,
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return None
    if out.returncode != 0:
        m = HTTP_CODE.search(out.stderr or "")
        if m and int(m.group(1)) in TEST_BLOCK:
            health.record("tests", int(m.group(1)))
            raise Blocked(m.group(1))
        return None
    try:
        streams = json.loads(out.stdout).get("streams", [])
    except ValueError:
        return None
    if not any(s.get("codec_type") in ("video", "audio") for s in streams):
        return None
    # toutes les pistes, dans l'ordre (« und » compris) : les applis s'en servent pour choisir le français
    return [((s.get("tags") or {}).get("language") or "").lower() for s in streams if s.get("codec_type") == "audio"]


def _lang_from_tags(langs: list[str]) -> str | None:
    langs = [l for l in langs if l not in IGNORED_TAGS]
    if not langs:
        return None
    return "fr" if any(l in FR_TAGS for l in langs) else "other"


def _whisper_lang(url: str) -> str | None:
    """Écoute 30 s (à 5 min du début si possible) et détecte la langue."""
    global _whisper
    with tempfile.TemporaryDirectory() as d:
        wav = os.path.join(d, "extrait.wav")
        ok = False
        for start in ("300", "0"):
            cmd = [
                "ffmpeg", "-v", "error", "-y", "-rw_timeout", "10000000",
                "-ss", start, "-i", url, "-t", "30",
                "-vn", "-ac", "1", "-ar", "16000", wav,
            ]
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=90)
            except subprocess.TimeoutExpired:
                continue
            if r.returncode == 0 and os.path.exists(wav) and os.path.getsize(wav) > 100_000:
                ok = True
                break
        if not ok:
            return None

        with _whisper_lock:
            if _whisper is None:
                from faster_whisper import WhisperModel
                models = os.path.join(os.path.dirname(config.DB_PATH), "models")
                _whisper = WhisperModel(
                    config.WHISPER_MODEL, device="cpu", compute_type="int8", download_root=models
                )
            _, info = _whisper.transcribe(wav, beam_size=1)

    if info.language_probability < 0.6:
        return "unsure"
    return "fr" if info.language == "fr" else "other"


# ---------------------------------------------------------------- test d'un flux

_stop = threading.Event()  # levé au premier refus du fournisseur : les tests restants du lot ne partent pas


def _check(row) -> dict:
    kind, sid, lang = row["type"], row["id"], row["lang"]
    if _stop.is_set():
        return {"type": kind, "id": sid, "blocked": True, "skipped": True}
    raw = json.loads(row["raw"])

    try:
        url = _url(kind, sid, raw)
    except provider.ProviderError as e:
        if e.status in TEST_BLOCK:
            _stop.set()
            return {"type": kind, "id": sid, "blocked": True}
        url = None
    except Exception:
        url = None

    try:
        langs = _probe(url) if url else None
    except Blocked:
        _stop.set()
        return {"type": kind, "id": sid, "blocked": True}
    if langs is None:
        fails = row["fail_count"] + 1
        result = {
            "status": "dead" if fails >= 2 else row["status"],
            "fail_count": fails,
            "probe_lang": row["probe_lang"],
        }
    else:
        probe_lang = row["probe_lang"]
        if lang == "unsure":
            probe_lang = _lang_from_tags(langs)
            if probe_lang is None and kind != "live":
                try:
                    probe_lang = _whisper_lang(url)
                except Exception:
                    log.exception("Whisper en échec (%s %s)", kind, sid)
                    probe_lang = None
        result = {"status": "ok", "fail_count": 0, "probe_lang": probe_lang, "audio": json.dumps(langs) if langs else None}

    time.sleep(config.TEST_PAUSE)
    result.update({"type": kind, "id": sid})
    return result


# ---------------------------------------------------------------- boucle

def _candidates(limit: int) -> list:
    now = int(time.time())
    cutoff = now - config.RECHECK_DAYS * 86400
    retry = now - 12 * 3600  # un premier échec est retesté 12 h plus tard
    with db.session() as conn:
        return conn.execute(
            "SELECT type, id, lang, raw, status, fail_count, probe_lang FROM streams "
            "WHERE type != 'series' AND (lang IN ('fr', 'unsure') OR keep = 1) AND ("
            "  checked_at IS NULL OR checked_at < ? "
            "  OR (fail_count = 1 AND checked_at < ?)"
            ") "
            "ORDER BY checked_at IS NOT NULL, type != 'live', lang != 'unsure', COALESCE(checked_at, 0), first_seen DESC "
            "LIMIT ?",
            (cutoff, retry, limit),
        ).fetchall()


def _save(results: list[dict]) -> None:
    now = int(time.time())
    with db.session() as conn:
        conn.executemany(
            "UPDATE streams SET status = :status, fail_count = :fail_count, "
            f"probe_lang = :probe_lang, audio = COALESCE(:audio, audio), checked_at = {now} "
            "WHERE type = :type AND id = :id",
            [{"audio": None, **r} for r in results],
        )
        for kind in {r["type"] for r in results}:
            db.recompute(conn, kind)


def run(limit: int | None = None) -> dict:
    """Teste les flux tant qu'on est dans la plage horaire (ou jusqu'à `limit` si donné)."""
    if not config.provider_ready():
        return {"status": "fournisseur non configuré"}
    if health.tests_paused():
        return {"status": "pause : le fournisseur a refusé une connexion récemment"}
    if not _run_lock.acquire(blocking=False):
        return {"status": "déjà en cours"}
    done = dead = 0
    _stop.clear()
    night = time.strftime("%Y%m%d", time.localtime(time.time() - 12 * 3600))  # une « nuit » va de midi à midi
    count = json.loads(db.get_meta("tests_nuit", "{}") or "{}")
    already = count.get("n", 0) if count.get("nuit") == night else 0
    try:
        with ThreadPoolExecutor(max_workers=config.TEST_CONNECTIONS) as pool:
            while limit is not None or in_window():
                if sync.running() or health.tests_paused():  # la synchro passe d'abord ; refus récent = pause
                    log.info("Tests suspendus (synchro en cours ou refus récent du fournisseur)")
                    break
                left = config.MAX_TESTS_NIGHT - already - done
                if limit is None and left <= 0:
                    log.info("Plafond de %d tests atteint pour cette nuit", config.MAX_TESTS_NIGHT)
                    break
                size = min(BATCH, left) if limit is None else min(BATCH, limit - done)
                if size <= 0:
                    break
                rows = _candidates(size)
                if not rows:
                    break
                results = list(pool.map(_check, rows))
                blocked = any(r.get("blocked") for r in results)
                results = [r for r in results if not r.get("blocked")]
                if results:
                    _save(results)
                    cache.rebuild()
                done += len(results)
                dead += sum(1 for r in results if r["status"] == "dead")
                failed = sum(1 for r in results if r["fail_count"] > 0)
                if len(results) >= 20 and failed / len(results) > 0.3:
                    alerts.send(
                        "morts", "Beaucoup de flux en panne",
                        f"{failed} flux sur {len(results)} ne répondent pas lors des derniers tests.", 12,
                    )
                log.info("Tests : %d flux vérifiés (%d morts dans ce lot)", done, dead)
                if blocked:
                    log.warning("Refus du fournisseur : tests en pause")
                    break
    finally:
        _run_lock.release()
        if limit is None and done:
            with db.session() as conn:
                db.set_meta(conn, "tests_nuit", json.dumps({"nuit": night, "n": already + done}))
    return {"testés": done, "morts": dead}


def stats() -> dict:
    with db.session() as conn:
        row = conn.execute(
            "SELECT "
            " SUM(checked_at IS NOT NULL) AS testes,"
            " SUM(type != 'series' AND lang IN ('fr', 'unsure') AND checked_at IS NULL) AS restants,"
            " SUM(status = 'dead') AS morts,"
            " SUM(probe_lang = 'fr') AS fr_verifies,"
            " SUM(probe_lang = 'other') AS etrangers_detectes "
            "FROM streams"
        ).fetchone()
    return {k: row[k] or 0 for k in row.keys()}
