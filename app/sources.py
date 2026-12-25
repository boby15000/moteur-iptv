"""Abonnements supplémentaires : synchro, état (date de fin, connexions), et comparatif.

Tout est fusionné dans une seule liste : une chaîne ou un film présent chez plusieurs fournisseurs
n'apparaît qu'une fois, avec les autres en secours. Un abonnement expiré ou suspendu est mis de côté :
son contenu passe sur les autres, et revient tout seul s'il est renouvelé.
"""
import json
import logging
import time

import httpx

from . import alerts, db, provider, rules

log = logging.getLogger("moteur.abonnements")

BLOCK = {401, 403, 405, 423, 429, 451, 456, 458, 461, 503, 507, 509, 512, 551}


def name(n: int) -> str:
    return provider.source(n)["nom"]


def user_info(n: int) -> dict:
    return json.loads(db.get_meta("user_info" if not n else f"user_info_{n}", "{}") or "{}")


def _state(n: int) -> dict:
    return json.loads(db.get_meta(f"src_etat_{n}", "{}") or "{}")


def expired(n: int) -> bool:
    """Abonnement fini : date de fin passée ou compte qui n'est plus actif."""
    info = user_info(n)
    if not info:
        return False
    try:
        exp = int(info.get("exp_date") or 0)
    except (TypeError, ValueError):
        exp = 0
    status = str(info.get("status") or "Active").lower()
    return (exp and exp < time.time()) or status not in ("active", "") or str(info.get("auth", "1")) == "0"


def inactive() -> set[int]:
    """Abonnements mis de côté (expirés), sauf s'ils l'étaient tous : on garde alors tout."""
    srcs = [s["n"] for s in provider.sources()]
    out = {n for n in srcs if expired(n)}
    return out if len(out) < len(srcs) else set()


def blocked(n: int) -> bool:
    if not n:
        from . import health
        return bool(health.blocked())
    st = _state(n)
    return bool(st.get("bloque_jusqu") and st["bloque_jusqu"] > time.time())


def sync_extras(sync_one) -> dict:
    """Synchronise chaque abonnement supplémentaire ; un abonnement en panne ne gêne pas les autres."""
    out = {}
    for s in provider.sources():
        n = s["n"]
        if not n:
            continue
        if blocked(n):
            out[s["nom"]] = "bloqué par le fournisseur, nouvel essai plus tard"
            continue
        try:
            info = provider.get(timeout=60, src=n).get("user_info") or {}
        except provider.ProviderError as e:
            _mark_blocked(n, e.status)
            out[s["nom"]] = f"injoignable : {e}"
            continue
        with db.session() as conn:
            db.set_meta(conn, f"user_info_{n}", json.dumps(info))
        from . import sync
        sync._check_expiry(info, s["nom"])
        stats = {}
        errors = sync_one(n, stats)
        if errors and any("HTTP" in e for e in errors):
            _mark_blocked(n, None)
        out[s["nom"]] = stats
    return out


def _mark_blocked(n: int, code) -> None:
    if code is not None and code not in BLOCK:
        return
    st = _state(n)
    st["bloque_jusqu"] = int(time.time()) + 3600
    with db.session() as conn:
        db.set_meta(conn, f"src_etat_{n}", json.dumps(st))


def poll_extras() -> None:
    """Toutes les 10 min, une demande légère par abonnement supplémentaire (connexions, date de fin)."""
    from . import cache
    before = inactive()
    for s in provider.sources():
        n = s["n"]
        if not n or blocked(n):
            continue
        st = {"at": int(time.time())}
        try:
            r = httpx.get(provider.api_url(n), params=provider.base_params(n), timeout=15, follow_redirects=True)
            st["http"] = r.status_code
            if r.status_code == 200:
                info = (r.json() or {}).get("user_info") or {}
                st.update({"active": int(info.get("active_cons") or 0), "max": int(info.get("max_connections") or 0)})
                with db.session() as conn:
                    db.set_meta(conn, f"user_info_{n}", json.dumps(info))
            elif r.status_code in BLOCK:
                st["bloque_jusqu"] = int(time.time()) + 3600
        except Exception as e:
            st["erreur"] = provider.redact(str(e))[:120]
        with db.session() as conn:
            db.set_meta(conn, f"src_etat_{n}", json.dumps(st))
    after = inactive()
    if after != before:
        for n in after - before:
            alerts.send(f"fin_{n}", f"Abonnement « {name(n)} » terminé",
                        "Ses chaînes et films passent sur tes autres abonnements.", 24 * 30)
        cache.request_rebuild()


# ---------------------------------------------------------------- comparatif

def _date(ts) -> str:
    try:
        ts = int(ts or 0)
    except (TypeError, ValueError):
        return "?"
    return time.strftime("%d/%m/%Y", time.localtime(ts)) if ts else "illimité"


def compare() -> list[dict]:
    """Ce que chaque abonnement apporte (contenu gardé en français), pour choisir lequel renouveler."""
    srcs = provider.sources()
    if len(srcs) < 2:
        return []
    from . import tmdb
    fiches = tmdb.load_all()
    owners: dict[tuple, set] = {}
    out = {s["n"]: {"n": s["n"], "nom": s["nom"], "chaines": 0, "films": 0, "series": 0, "replay": 0,
                    "hd": 0, "exclusifs": 0, "pannes": 0} for s in srcs}
    with db.session() as conn:
        rows = conn.execute("SELECT type, id, name, src, keep, status, raw FROM streams").fetchall()
    for r in rows:
        o = out.get(r["src"])
        if not o:
            continue
        if r["status"] == "dead":
            o["pannes"] += 1
        if not r["keep"]:
            continue
        kind = r["type"]
        o[{"live": "chaines", "vod": "films", "series": "series"}[kind]] += 1
        if rules.quality(r["name"]) <= 2:  # 8K, 4K, FHD
            o["hd"] += 1
        if kind == "live":
            if '"tv_archive": 1' in r["raw"] or '"tv_archive": "1"' in r["raw"]:
                o["replay"] += 1
            key = ("live", rules.norm(r["name"]))
        else:
            t = fiches.get((kind, r["id"]))
            key = (kind, str(t["tmdb_id"])) if t else (kind, rules.norm(rules.display_name(r["name"])))
        owners.setdefault(key, set()).add(r["src"])
    for who in owners.values():
        if len(who) == 1:
            out[next(iter(who))]["exclusifs"] += 1
    off = inactive()
    for s in srcs:
        o = out[s["n"]]
        info = user_info(s["n"])
        o["fin"] = _date(info.get("exp_date"))
        o["connexions"] = info.get("max_connections") or "?"
        o["expire"] = s["n"] in off
        o["bloque"] = blocked(s["n"])
    return list(out.values())
