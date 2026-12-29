"""Synchronisation du catalogue fournisseur -> base locale, avec filtre français."""
import json
import logging
import threading
import time

from . import alerts, cache, config, db, filters, health, provider, refdata, sources

log = logging.getLogger("moteur.sync")

ACTIONS = {
    "live": ("get_live_categories", "get_live_streams", "stream_id"),
    "vod": ("get_vod_categories", "get_vod_streams", "stream_id"),
    "series": ("get_series_categories", "get_series", "series_id"),
}

_lock = threading.Lock()


def _keep(lang: str) -> int:
    if lang == "fr":
        return 1
    if lang == "unsure" and config.KEEP_UNSURE:
        return 1
    return 0


def running() -> bool:
    return _lock.locked()


def run() -> dict:
    if not config.provider_ready():
        log.info("Fournisseur non configuré : synchro ignorée")
        return {"status": "fournisseur non configuré"}
    if not _lock.acquire(blocking=False):
        return {"status": "déjà en cours"}
    try:
        main_ok = not health.blocked() or health.retry_due(force=True)
        stats, err = {}, None
        if main_ok:
            try:
                stats = _run()
            except provider.ProviderError as e:
                err = e
        else:
            stats = {"status": "principal toujours bloqué par le fournisseur (prochaine vérification dans 1 h)"}
        extra = sources.sync_extras(_sync_source)  # abonnements supplémentaires, chacun de son côté
        if extra:
            stats["autres_abonnements"] = extra
            cache.rebuild()
        if err:
            raise err
        return stats
    finally:
        _lock.release()


def _run() -> dict:
    started = time.time()
    stats = {}

    refdata.refresh()
    try:
        info = provider.get(timeout=60)
    except provider.ProviderError as e:
        health.mark_blocked(None, str(e))
        raise

    with db.session() as conn:
        db.set_meta(conn, "user_info", json.dumps(info.get("user_info", {})))
    _check_expiry(info.get("user_info") or {}, sources.name(0))

    errors = _sync_source(0, stats)
    if not errors:  # restes d'un abonnement supprimé ou devenu le principal
        known = [s["n"] for s in provider.sources()]
        with db.session() as conn:
            for table in ("streams", "categories"):
                conn.execute(f"DELETE FROM {table} WHERE src NOT IN ({','.join('?' * len(known))})", known)

    with db.session() as conn:
        db.set_meta(conn, "last_sync", str(int(time.time())))
        db.set_meta(conn, "last_stats", json.dumps(stats, ensure_ascii=False))

    cache.rebuild()

    if not errors:
        health.clear_blocked()
    if len(errors) == len(ACTIONS):
        raise provider.ProviderError("; ".join(errors))
    if errors:
        stats["incomplet"] = errors
    stats["durée_s"] = round(time.time() - started)
    return stats


def _sync_source(src: int, stats: dict) -> list[str]:
    """Liste d'un abonnement -> base locale. Ses numéros sont décalés (voir provider.gid)."""
    errors = []
    for kind, (cat_action, list_action, id_field) in ACTIONS.items():
        log.info("Synchro %s (%s)...", kind, sources.name(src))
        try:
            categories = provider.get(cat_action, src=src) or []
            items = provider.get(list_action, src=src) or []
        except provider.ProviderError as e:
            # cette rubrique garde sa liste précédente ; les autres continuent
            log.warning("Synchro %s impossible : %s", kind, e)
            errors.append(f"{kind} : {e}")
            if not src:
                health.mark_blocked(e.action or cat_action, str(e))
            stats[kind] = {"erreur": str(e)}
            continue
        if src:
            for c in categories:
                c["category_id"] = provider.gidv(src, c.get("category_id"))
            for it in items:
                it[id_field] = provider.gidv(src, it.get(id_field))
                it["category_id"] = provider.gidv(src, it.get("category_id"))

        cat_names = {}
        cat_lang = {}
        with db.session() as conn:
            conn.execute("DELETE FROM categories WHERE type = ? AND src = ?", (kind, src))
            for c in categories:
                cid = str(c.get("category_id"))
                name = c.get("category_name") or ""
                lang = filters.detect(name)
                cat_names[cid] = name
                cat_lang[cid] = lang
                conn.execute(
                    "INSERT OR REPLACE INTO categories (type, id, name, lang, keep, src) VALUES (?, ?, ?, ?, ?, ?)",
                    (kind, cid, name, lang, _keep(lang), src),
                )

            seen_ids = []
            kept = 0
            now = int(time.time())
            for it in items:
                sid = str(it.get(id_field))
                cid = str(it.get("category_id"))
                name = it.get("name") or ""
                lang = filters.detect(cat_names.get(cid, ""), name)
                keep = _keep(lang)
                kept += keep
                seen_ids.append(sid)
                conn.execute(
                    "INSERT INTO streams (type, id, name, category_id, lang, keep, raw, first_seen, src) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(type, id) DO UPDATE SET "
                    "name = excluded.name, category_id = excluded.category_id, "
                    "lang = excluded.lang, keep = excluded.keep, raw = excluded.raw, src = excluded.src",
                    (kind, sid, name, cid, lang, keep, json.dumps(it), now, src),
                )

            # Supprime ce qui a disparu chez le fournisseur
            conn.execute("CREATE TEMP TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY)")
            conn.execute("DELETE FROM seen")
            conn.executemany("INSERT OR IGNORE INTO seen (id) VALUES (?)", [(i,) for i in seen_ids])
            conn.execute(
                "DELETE FROM streams WHERE type = ? AND src = ? AND id NOT IN (SELECT id FROM seen)", (kind, src)
            )

            # Applique aussi les résultats des tests (flux morts, langue vérifiée)
            db.recompute(conn, kind)
            kept = conn.execute(
                "SELECT COUNT(*) FROM streams WHERE type = ? AND src = ? AND keep = 1", (kind, src)
            ).fetchone()[0]

        stats[kind] = {"total": len(items), "gardés": kept}
        log.info("%s : %d gardés sur %d", kind, kept, len(items))
    return errors


def _check_expiry(user_info: dict, nom: str = "") -> None:
    try:
        exp = int(user_info.get("exp_date") or 0)
    except (TypeError, ValueError):
        return
    days = (exp - time.time()) / 86400
    if exp and days < 7:
        when = time.strftime("%d/%m/%Y", time.localtime(exp))
        alerts.send(f"expiration_{nom}", f"Abonnement « {nom} » bientôt expiré" if nom else "Abonnement IPTV bientôt expiré",
                    f"Il expire le {when} (dans {max(0, int(days))} jours). "
                    "S'il n'est pas renouvelé, ses chaînes et films passeront sur tes autres abonnements.", 24)
