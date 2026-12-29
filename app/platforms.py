"""Plateformes de streaming (Netflix, Prime Video, HBO Max…) des films et séries, en France.

TMDB donne, par plateforme, la liste des titres disponibles avec abonnement ou gratuitement, du plus au
moins populaire. Elle est relue une fois par semaine, car les catalogues bougent. À défaut (pas de clé TMDB,
titre inconnu), la plateforme est reconnue dans le nom de la catégorie du fournisseur.
"""
import json
import logging
import re
import threading
import time

from . import cache, db, rules, settings, tmdb

log = logging.getLogger("moteur.plateformes")

REFRESH_DAYS = 7
MAX_PAGES = 500  # limite de TMDB (20 titres par page)

# clé, nom affiché, nom chez TMDB, nom dans les catégories du fournisseur
PLATFORMS = [
    ("netflix", "Netflix", r"^netflix", r"netflix|\bnflx\b"),
    ("prime", "Prime Video", r"^amazon prime video", r"amazon|prime ?video|\bprime\b|\bamzn?\b"),
    ("disney", "Disney+", r"^disney ?(plus|\+)", r"disney ?(\+|plus)"),
    ("hbo", "HBO Max", r"^(hbo ?max|max$)", r"\bhbo\b|\bmax\b"),
    ("canal", "Canal+", r"^canal ?\+", r"canal ?(\+|plus)|mycanal"),
    ("apple", "Apple TV+", r"^apple tv( plus| ?\+)?$", r"apple"),
    ("paramount", "Paramount+", r"^paramount", r"paramount"),
    ("crunchyroll", "Crunchyroll", r"^crunchyroll", r"crunchy"),
    ("adn", "ADN", r"^(adn\b|anime digital)", r"\badn\b|anime digital"),
    ("ocs", "OCS", r"^(cine ?\+ ?)?ocs", r"\bocs\b"),
    ("universal", "Universal+", r"^universal ?\+", r"universal ?(\+|plus)"),
    ("tf1", "TF1+", r"^(my)?tf1", r"tf1 ?(\+|plus)|mytf1"),
    ("m6", "M6+", r"^(m6 ?\+|6play)", r"m6 ?(\+|plus)|6play"),
    ("francetv", "France TV", r"^france ?\.?tv", r"france ?\.?tv"),
    ("arte", "Arte", r"^arte\b", r"\barte\b"),
]
NAMES = {k: n for k, n, *_ in PLATFORMS}

_lock = threading.Lock()


def _norm(s: str) -> str:
    return rules.strip_accents(s or "").lower().strip()


def from_category(name: str) -> list[str]:
    n = _norm(name)
    return [k for k, _, _, rx in PLATFORMS if re.search(rx, n)]


def order() -> list[str]:
    pref = [k for k in (settings.get("plateformes") or {}).get("ordre", []) if k in NAMES]
    return pref + [k for k in NAMES if k not in pref]


def hidden() -> set[str]:
    return set((settings.get("plateformes") or {}).get("masquees", []))


def titles(kind: str) -> dict[str, list[str]]:
    """{plateforme: [numéros TMDB, du plus au moins populaire]}"""
    return json.loads(db.get_meta(f"plateformes_{kind}", "{}") or "{}")


def last_update() -> int:
    return int(db.get_meta("plateformes_maj", "0") or 0)


def running() -> bool:
    return _lock.locked()


def run(force: bool = False) -> dict:
    if not tmdb.enabled():
        return {"status": "clé TMDB absente"}
    if not force and time.time() - last_update() < REFRESH_DAYS * 86400:
        return {"status": "à jour"}
    if not _lock.acquire(blocking=False):
        return {"status": "déjà en cours"}
    stats, errors = {}, 0
    try:
        with tmdb._client() as c:
            for kind, path in (("vod", "movie"), ("series", "tv")):
                known = titles(kind)
                offers = (tmdb._get(c, f"/watch/providers/{path}", watch_region="FR", language="fr-FR") or {}).get("results") or []
                for key, _, rx, _ in PLATFORMS:
                    ids = [str(o["provider_id"]) for o in offers if re.search(rx, _norm(o.get("provider_name")))]
                    if not ids:
                        continue
                    try:
                        known[key] = _discover(c, path, ids)
                        stats[f"{key}_{kind}"] = len(known[key])
                    except Exception as e:  # cette plateforme garde sa liste précédente
                        errors += 1
                        log.warning("Plateforme %s (%s) : %s", key, kind, type(e).__name__)
                with db.session() as conn:
                    db.set_meta(conn, f"plateformes_{kind}", json.dumps(known))
        if stats:
            with db.session() as conn:
                db.set_meta(conn, "plateformes_maj", str(int(time.time())))
    finally:
        _lock.release()
    cache.rebuild()
    return {"titres": sum(stats.values()), "erreurs": errors}


def _discover(c, path: str, provider_ids: list[str]) -> list[str]:
    out, page, pages = [], 1, 1
    while page <= min(pages, MAX_PAGES):
        res = tmdb._get(c, f"/discover/{path}", language="fr-FR", watch_region="FR", sort_by="popularity.desc", page=page,
                        with_watch_providers="|".join(provider_ids), with_watch_monetization_types="flatrate|free|ads")
        if res is None:
            raise RuntimeError("TMDB ne répond pas")
        pages = int(res.get("total_pages") or 1)
        out += [str(x["id"]) for x in res.get("results") or []]
        page += 1
    return list(dict.fromkeys(out))
