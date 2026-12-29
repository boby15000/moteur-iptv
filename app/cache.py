"""Cache mémoire des listes Xtream, reconstruit après chaque synchro / test / TMDB / réglage.

Une version par profil (le profil principal voit tout, les profils enfants sont filtrés).
Chaque liste est gardée en JSON brut et en version gzip, prête à envoyer.
"""
import gzip
import json
import logging
import threading

from . import rules, settings

log = logging.getLogger("moteur.cache")

_lock = threading.Lock()
_build_lock = threading.Lock()
_cache: dict[tuple, tuple[bytes, bytes]] = {}
_catalog: dict[tuple, tuple[list, list]] = {}
_variants: dict[str, dict] = {}
_revision = 0

KIDS_GENRES = ("animation", "familial")
AGE_ALIASES = {"U": 0, "TP": 0, "0": 0, "TOUS PUBLICS": 0, "ALL": 0}


def _pack(obj) -> tuple[bytes, bytes]:
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
    return data, gzip.compress(data, compresslevel=6)


# ---------------------------------------------------------------- profils

def _age(value) -> int | None:
    v = str(value or "").strip().upper().lstrip("-+")
    if v in AGE_ALIASES:
        return AGE_ALIASES[v]
    return int(v) if v.isdigit() else None


def _allowed(item: dict, kind: str, profile: dict, live_groups: set) -> bool:
    if kind == "live":
        return str(item.get("category_id")) in live_groups
    age = _age(item.get("age"))
    if age is None:  # âge inconnu : seulement l'animation / le familial
        genre = rules.strip_accents(str(item.get("genre") or "")).lower()
        return any(g in genre for g in KIDS_GENRES)
    return age <= int(profile["age_max"])


def _filter(kind: str, cats: list, items: list, profile: dict) -> tuple[list, list]:
    groups = profile.get("groupes") or settings.DEFAULT_KIDS_GROUPS
    live_groups = {rules.GROUP_ID[g] for g in groups if g in rules.GROUP_ID}
    kept = [it for it in items if _allowed(it, kind, profile, live_groups)]
    used = {str(it.get("category_id")) for it in kept}
    return [c for c in cats if str(c["category_id"]) in used], kept


def _views(built: dict) -> dict[str, dict]:
    """pid -> {kind: (cats, items)} ; pid "" = catalogue complet."""
    views = {"": {k: (v[0], v[1]) for k, v in built.items()}}
    for p in settings.profiles():
        if p.get("age_max") in (None, ""):
            views[p["identifiant"]] = views[""]
        else:
            views[p["identifiant"]] = {
                k: _filter(k, v[0], v[1], p) for k, v in built.items()
            }
    return views


# ---------------------------------------------------------------- liste légère (IPTVNFO)

LIGHT_FIELDS = {
    "vod": ("stream_id", "name", "stream_icon", "container_extension", "rating", "year", "releaseDate", "added",
            "tmdb", "age", "genre", "audio_langs"),
    "series": ("series_id", "name", "cover", "rating", "year", "releaseDate", "last_modified",
               "tmdb", "age", "genre", "audio_langs"),
}
_SMART = ("Nouveautés", "Tendances", "Les mieux noté", "Saga · ", "Genre · ", "Plateforme · ")


def _light(kind: str, cats: list, items: list) -> dict:
    """Chaque film ou série une seule fois, sans les longs textes ; « listes » donne le contenu de chaque
    rubrique (positions dans « items », dans l'ordre). La liste complète répète les fiches dans chaque
    rubrique : trop lourd pour la mémoire d'une télé ou d'un téléphone."""
    names = {str(c["category_id"]): c["category_name"] for c in cats}
    id_field = LIGHT_FIELDS[kind][0]
    pos: dict[str, int] = {}
    out: list[dict] = []
    lists: dict[str, list[int]] = {cid: [] for cid in names}
    for it in items:
        cid, key = str(it.get("category_id")), str(it.get(id_field))
        if cid not in lists:
            continue
        if key not in pos:
            pos[key] = len(out)
            x = {k: it[k] for k in LIGHT_FIELDS[kind] if it.get(k) not in (None, "")}
            if it.get("age") is not None:
                x["age"] = it["age"]
            if kind == "series":
                x["plot"] = str(it.get("plot") or "")[:300]
                back = it.get("backdrop_path")
                x["backdrop_path"] = back[:1] if isinstance(back, list) else back
            x["category_id"] = cid
            out.append(x)
        elif not names[cid].startswith(_SMART):
            out[pos[key]]["category_id"] = cid  # rubrique d'origine plutôt qu'une rubrique automatique
        lists[cid].append(pos[key])
    return {"items": out, "listes": [{"category_id": c, "category_name": n, "items": lists[c]} for c, n in names.items()]}


# ---------------------------------------------------------------- reconstruction

def revision() -> int:
    """Change à chaque reconstruction du catalogue."""
    return _revision


def rebuild() -> None:
    global _revision
    from . import catalog  # import tardif (catalog dépend de tmdb qui dépend du cache)

    with _build_lock:
        built = catalog.build()
        new: dict[tuple, tuple[bytes, bytes]] = {}
        structured: dict[tuple, tuple[list, list]] = {}

        for pid, view in _views(built).items():
            for kind, (cats, items) in view.items():
                structured[(kind, pid)] = (cats, items)
                new[("cat", kind, pid)] = _pack(cats)
                new[("list", kind, None, pid)] = _pack(items)
                if kind in LIGHT_FIELDS:
                    new[("light", kind, pid)] = _pack(_light(kind, cats, items))
                by_cat: dict[str, list] = {}
                for it in items:
                    by_cat.setdefault(str(it.get("category_id")), []).append(it)
                for cid, lst in by_cat.items():
                    new[("list", kind, cid, pid)] = _pack(lst)

        variants = {"live": built["live"][2], "movie": built["vod"][2]}

        with _lock:
            _cache.clear()
            _cache.update(new)
            _catalog.clear()
            _catalog.update(structured)
            _variants.clear()
            _variants.update(variants)
            _revision += 1

    size = sum(len(gz) for _, gz in new.values()) // 1024
    log.info("Cache reconstruit : %d listes, %d Ko compressés", len(new), size)


_pending = threading.Event()


def request_rebuild() -> None:
    """Demande une reconstruction (faite au prochain passage du planificateur, pas à chaque info)."""
    _pending.set()


def rebuild_if_pending() -> None:
    if _pending.is_set():
        _pending.clear()
        rebuild()


def get(key: tuple) -> tuple[bytes, bytes]:
    with _lock:
        return _cache.get(key) or _pack([])


def ensure(pid: str) -> None:
    """Profil créé à l'instant : son catalogue est préparé tout de suite (sinon l'appli recevrait des listes vides)."""
    with _lock:
        ready = ("cat", "live", pid) in _cache
    if not ready:
        rebuild()


def structured(kind: str, pid: str = "") -> tuple[list, list]:
    with _lock:
        return _catalog.get((kind, pid), ([], []))


def archive_id(stream_id: str) -> str:
    """Identifiant chez le fournisseur de la version de la chaîne qui a le replay."""
    v = variants("live", f"arch:{stream_id}")
    return v[0][0] if v else stream_id


def variants(kind: str, stream_id: str) -> list[tuple[str, str]]:
    with _lock:
        return _variants.get(kind, {}).get(stream_id, [])
