"""Construit le catalogue final servi aux applis :
- direct : une entrée par chaîne (meilleure version + secours), groupes, ordre TNT, logos, radios ;
- films : une entrée par film (TMDB), Nouveautés, Tendances, Sagas, Genres, Replays par chaîne ;
- séries : fiches TMDB, Nouveautés, Tendances, Genres.

Chaque type renvoie (catégories, éléments, variantes) ; `variantes` associe l'identifiant
affiché à la liste des versions à essayer dans l'ordre : {id: [(id, extension), ...]}.
"""
import json

from . import db, refdata, rules, tmdb

REPLAY_BASE = 2000      # « Replay · chaîne »
NEW_ID = "3001"         # Nouveautés
TREND_ID = "3002"       # Tendances
SAGA_BASE = 3100        # « Saga · ... »
GENRE_BASE = 3500       # « Genre · ... »
NEW_COUNT = 100
MIN_SAGA = 3
MIN_GENRE = 5


def _rows(conn, kind):
    return conn.execute(
        "SELECT s.id, s.name, s.category_id, s.raw, c.name AS cat_name FROM streams s "
        "LEFT JOIN categories c ON c.type = s.type AND c.id = s.category_id "
        "WHERE s.type = ? AND s.keep = 1",
        (kind,),
    ).fetchall()


def _sort_key(item: dict) -> str:
    return rules.strip_accents(str(item.get("name", ""))).lower()


def _ts(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- direct

def _live(conn) -> tuple[list, list, dict]:
    order = rules.channel_order()
    radios = refdata.radios()
    clusters: dict[tuple, list] = {}

    for r in _rows(conn, "live"):
        cat_name = r["cat_name"] or ""
        if rules.is_replay_category(cat_name):
            continue
        is_radio = rules.is_radio_category(cat_name)
        if is_radio and radios:
            continue  # remplacées par la liste de radios connues

        raw = json.loads(r["raw"])
        key = rules.norm(r["name"]) or f"id{r['id']}"
        ref = refdata.channel(r["name"])
        tnt = order.get(key)
        if tnt is None and ref:
            tnt = order.get(rules.norm(ref["name"]))
        group = "Radios" if is_radio else rules.group_for(r["name"], ref, cat_name, tnt)

        name = ref["name"] if ref else rules.QUALITY.sub("", rules.display_name(r["name"])).strip(" -|")
        raw["name"] = name or rules.display_name(r["name"])
        if ref and ref.get("logo"):
            raw["stream_icon"] = ref["logo"]
        raw["category_id"] = rules.GROUP_ID[group]
        clusters.setdefault((rules.GROUP_ID[group], key), []).append(
            (rules.quality(r["name"]), tnt if tnt is not None else 999, raw)
        )

    entries, variants = [], {}
    for (gid, key), versions in clusters.items():
        versions.sort(key=lambda v: v[0])
        best = versions[0][2]
        entries.append((gid, versions[0][1], key, best))
        if len(versions) > 1:
            variants[str(best["stream_id"])] = [(str(v[2]["stream_id"]), "ts") for v in versions]

    for i, radio in enumerate(radios):
        entries.append((rules.GROUP_ID["Radios"], i, "", {
            "name": radio["name"],
            "stream_type": "radio_streams",
            "stream_id": radio["stream_id"],
            "stream_icon": radio["logo"],
            "epg_channel_id": "",
            "category_id": rules.GROUP_ID["Radios"],
            "tv_archive": 0,
        }))

    entries.sort(key=lambda t: t[:3])
    streams = []
    for n, t in enumerate(entries, 1):
        t[3]["num"] = n
        streams.append(t[3])

    used = {s["category_id"] for s in streams}
    cats = [
        {"category_id": gid, "category_name": name, "parent_id": 0}
        for gid, name in rules.GROUPS if gid in used
    ]
    return cats, streams, variants


# ---------------------------------------------------------------- TMDB

def _apply_tmdb(raw: dict, t: dict, provider_name: str) -> None:
    q = rules.quality(provider_name)
    tag = {0: " · 8K", 1: " · 4K"}.get(q, "")
    raw["name"] = f"{t['title']} ({t['year']}){tag}" if t["year"] else f"{t['title']}{tag}"
    if t["poster"]:
        raw["stream_icon"] = raw["cover"] = t["poster"]
    raw["rating"] = str(t["rating"])
    raw["rating_5based"] = round(t["rating"] / 2, 1)
    raw["plot"] = t["plot"] or raw.get("plot", "")
    raw["genre"] = ", ".join(t["genres"])
    raw["cast"] = ", ".join(t["cast"])
    raw["director"] = ", ".join(t["director"])
    raw["releaseDate"] = t["release_date"]
    raw["year"] = t["year"]
    raw["age"] = t["age"]
    raw["tmdb"] = str(t["tmdb_id"])
    if t.get("collection"):
        raw["collection"] = t["collection"]["name"]
    if t["backdrop"]:
        raw["backdrop_path"] = [t["backdrop"]]


def _dedup(items: list[tuple[int, str, dict]]) -> tuple[list, dict]:
    """items = [(qualité, extension, raw)] ; regroupe les doublons ayant la même fiche TMDB."""
    groups: dict[str, list] = {}
    alone = []
    for q, ext, raw in items:
        if raw.get("tmdb"):
            groups.setdefault(raw["tmdb"], []).append((q, ext, raw))
        else:
            alone.append(raw)
    out, variants = alone, {}
    id_field = "stream_id" if "stream_id" in (items[0][2] if items else {}) else "series_id"
    for versions in groups.values():
        versions.sort(key=lambda v: v[0])
        best = versions[0][2]
        out.append(best)
        if len(versions) > 1 and id_field == "stream_id":
            variants[str(best["stream_id"])] = [(str(v[2]["stream_id"]), v[1]) for v in versions]
    return out, variants


# ---------------------------------------------------------------- catégories intelligentes

def _copy(item: dict, cid: str) -> dict:
    c = dict(item)
    c["category_id"] = cid
    return c


def _smart(items: list[dict], kind: str, date_field: str, with_sagas: bool) -> tuple[list, list, list]:
    """Retourne (catégories du haut, catégories du bas, copies d'éléments)."""
    top, bottom, extra = [], [], []

    recent = sorted(items, key=lambda x: _ts(x.get(date_field)), reverse=True)[:NEW_COUNT]
    if recent and _ts(recent[0].get(date_field)):
        top.append({"category_id": NEW_ID, "category_name": "Nouveautés", "parent_id": 0})
        extra += [_copy(x, NEW_ID) for x in recent]

    trending = tmdb.trending(kind)
    if trending:
        rank = {tid: i for i, tid in enumerate(trending)}
        hot = sorted((x for x in items if x.get("tmdb") in rank), key=lambda x: rank[x["tmdb"]])
        if hot:
            top.append({"category_id": TREND_ID, "category_name": "Tendances", "parent_id": 0})
            extra += [_copy(x, TREND_ID) for x in hot]

    if with_sagas:
        sagas: dict[str, list] = {}
        for x in items:
            if x.get("collection"):
                sagas.setdefault(x["collection"], []).append(x)
        for i, name in enumerate(sorted(n for n, v in sagas.items() if len(v) >= MIN_SAGA)):
            cid = str(SAGA_BASE + i)
            bottom.append({"category_id": cid, "category_name": f"Saga · {name}", "parent_id": 0})
            films = sorted(sagas[name], key=lambda x: x.get("releaseDate") or "")
            extra += [_copy(x, cid) for x in films]

    genres: dict[str, list] = {}
    for x in items:
        for g in filter(None, (s.strip() for s in str(x.get("genre") or "").split(","))):
            genres.setdefault(g, []).append(x)
    for i, name in enumerate(sorted(n for n, v in genres.items() if len(v) >= MIN_GENRE)):
        cid = str(GENRE_BASE + i)
        bottom.append({"category_id": cid, "category_name": f"Genre · {name}", "parent_id": 0})
        extra += [_copy(x, cid) for x in sorted(genres[name], key=_sort_key)]

    return top, bottom, extra


# ---------------------------------------------------------------- films + replays

def _channel_of(cat_name: str, title: str) -> str:
    """Devine la chaîne d'un replay à partir de la catégorie ou du titre."""
    for text in (cat_name, title):
        cleaned = rules.strip_accents(text or "").lower()
        cleaned = cleaned.replace("replay", " ").replace("rattrapage", " ")
        for part in [cleaned, *cleaned.replace("|", "-").split("-")]:
            ref = refdata.channel(part)
            if ref:
                return ref["name"]
    rest = (cat_name or "").replace("REPLAY", "").replace("Replay", "").strip(" |:-")
    return rules.display_name(rest) or "Divers"


def _vod(conn, fiches: dict) -> tuple[list, list, dict]:
    films, replays, cat_names = [], {}, {}

    for r in _rows(conn, "vod"):
        raw = json.loads(r["raw"])
        cat_name = r["cat_name"] or ""
        if rules.is_replay_category(cat_name):
            channel = _channel_of(cat_name, r["name"])
            date = rules.replay_date(r["name"]) or ""
            raw["name"] = rules.display_name(r["name"])
            replays.setdefault(channel, []).append((date, raw))
            continue
        t = fiches.get(("vod", r["id"]))
        if t:
            _apply_tmdb(raw, t, r["name"])
        else:
            raw["name"] = rules.display_name(r["name"])
        cat_names[r["category_id"]] = cat_name
        films.append((rules.quality(r["name"]), raw.get("container_extension") or "mp4", raw))

    films, variants = _dedup(films)
    films.sort(key=_sort_key)
    cats = [
        {"category_id": cid, "category_name": name, "parent_id": 0}
        for cid, name in sorted(cat_names.items(), key=lambda c: c[1])
        if any(str(f.get("category_id")) == str(cid) for f in films)
    ]
    top, bottom, extra = _smart(films, "vod", "added", with_sagas=True)
    items = films + extra
    cats = top + cats + bottom

    # Replays : une catégorie par chaîne, du plus récent au plus ancien
    for i, channel in enumerate(sorted(replays), 1):
        cid = str(REPLAY_BASE + i)
        cats.append({"category_id": cid, "category_name": f"Replay · {channel}", "parent_id": 0})
        entries = sorted(replays[channel], key=lambda e: (e[0], e[1].get("name", "")), reverse=True)
        for _, raw in entries:
            raw["category_id"] = cid
            items.append(raw)

    return cats, items, variants


# ---------------------------------------------------------------- séries

def _series(conn, fiches: dict) -> tuple[list, list, dict]:
    series, cat_names = [], {}
    for r in _rows(conn, "series"):
        raw = json.loads(r["raw"])
        t = fiches.get(("series", r["id"]))
        if t:
            _apply_tmdb(raw, t, r["name"])
        else:
            raw["name"] = rules.display_name(r["name"])
        cat_names[r["category_id"]] = r["cat_name"] or ""
        series.append((rules.quality(r["name"]), "", raw))

    series, _ = _dedup(series)
    series.sort(key=_sort_key)
    cats = [
        {"category_id": cid, "category_name": name, "parent_id": 0}
        for cid, name in sorted(cat_names.items(), key=lambda c: c[1])
        if any(str(s.get("category_id")) == str(cid) for s in series)
    ]
    top, bottom, extra = _smart(series, "series", "last_modified", with_sagas=False)
    return top + cats + bottom, series + extra, {}


def build() -> dict[str, tuple[list, list, dict]]:
    fiches = tmdb.load_all()
    with db.session() as conn:
        return {
            "live": _live(conn),
            "vod": _vod(conn, fiches),
            "series": _series(conn, fiches),
        }
