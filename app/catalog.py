"""Construit le catalogue final servi aux applis :
- direct : une entrée par chaîne (meilleure version + secours), groupes, ordre TNT, logos, radios ;
- films : une entrée par film (TMDB), Nouveautés, Tendances, Sagas, Genres, Replays par chaîne ;
- séries : fiches TMDB, Nouveautés, Tendances, Genres.

Chaque type renvoie (catégories, éléments, variantes) ; `variantes` associe l'identifiant
affiché à la liste des versions à essayer dans l'ordre : {id: [(id, extension), ...]}.
"""
import json

from . import db, mdblist, platforms, provider, refdata, rules, settings, sources, tmdb

REPLAY_BASE = 2000      # « Replay · chaîne »
NEW_ID = "3001"         # Nouveautés
TREND_ID = "3002"       # Tendances
PLATFORM_BASE = 3300    # « Plateforme · ... »
SAGA_BASE = 900000      # « Saga · ... » (souvent plusieurs centaines : loin des autres numéros)
GENRE_BASE = 3500       # « Genre · ... »
NEW_COUNT = 100
MIN_SAGA = 3
MIN_GENRE = 5
MIN_PLATFORM = 3


def _rows(conn, kind):
    off = sources.inactive()  # abonnements expirés : leur contenu passe sur les autres
    skip = f" AND s.src NOT IN ({','.join(str(int(n)) for n in off)})" if off else ""
    return conn.execute(
        "SELECT s.id, s.name, s.category_id, s.raw, s.audio, s.src, c.name AS cat_name FROM streams s "
        "LEFT JOIN categories c ON c.type = s.type AND c.id = s.category_id "
        f"WHERE s.type = ? AND s.keep = 1{skip} ORDER BY s.src",
        (kind,),
    ).fetchall()


def _load(r) -> dict:
    """JSON d'origine du fournisseur + ordre des pistes audio vu par les tests (pour choisir le français)."""
    raw = json.loads(r["raw"])
    if r["audio"]:
        raw["audio_langs"] = json.loads(r["audio"])
    return raw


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
    pref = "FHD"  # lancée d'office quand une appli ne propose pas le choix ; les autres qualités sont toutes transmises
    sources_list = provider.sources()

    for r in _rows(conn, "live"):
        cat_name = r["cat_name"] or ""
        if rules.is_replay_category(cat_name):
            continue
        is_radio = rules.is_radio_category(cat_name)
        if is_radio and radios:
            continue  # remplacées par la liste de radios connues

        raw = _load(r)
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
        label = rules.quality_label(r["name"])
        raw["qualite"] = rules.LIVE_LABELS[label]
        raw["_src"] = r["src"]
        clusters.setdefault((rules.GROUP_ID[group], key), []).append(
            (rules.live_rank(label, pref), tnt if tnt is not None else 999, raw)
        )

    multi = len({s["n"] for s in sources_list}) > 1
    entries, variants = [], {}
    for (gid, key), versions in clusters.items():
        versions.sort(key=lambda v: v[0])  # tri stable : à qualité égale, l'abonnement principal d'abord
        best = versions[0][2]
        entries.append((gid, versions[0][1], key, best))
        # Qualités disponibles, dans l'ordre de préférence : les applis proposent de changer (IPTVNFO, Nuvio)
        noms = {s["n"]: s["nom"] for s in sources_list}
        qualites = [{"stream_id": v[2]["stream_id"], "qualite": v[2]["qualite"],
                     **({"abonnement": noms.get(v[2]["_src"], "")} if multi else {})} for v in versions]
        seen: dict[str, int] = {}
        for q in qualites:  # même qualité en double : « HD », « HD 2 »
            seen[q["qualite"]] = seen.get(q["qualite"], 0) + 1
            if seen[q["qualite"]] > 1:
                q["qualite"] += f" {seen[q['qualite']]}"
        for v in versions:
            v[2].pop("_src", None)
        if len(versions) > 1:
            best["qualites"] = qualites
            variants[str(best["stream_id"])] = [(str(v[2]["stream_id"]), "ts") for v in versions]
            if not best.get("epg_channel_id"):  # guide TV d'une autre version (autre abonnement par ex.)
                best["epg_channel_id"] = next((v[2]["epg_channel_id"] for v in versions if v[2].get("epg_channel_id")), "")
            # Meilleure version sans replay : on prend le replay d'une autre version de la même chaîne
            if str(best.get("tv_archive") or "0") != "1":
                arch = next((v[2] for v in versions if str(v[2].get("tv_archive") or "0") == "1"), None)
                if arch:
                    best["tv_archive"] = 1
                    best["tv_archive_duration"] = arch.get("tv_archive_duration")
                    best["epg_channel_id"] = best.get("epg_channel_id") or arch.get("epg_channel_id")
                    variants[f"arch:{best['stream_id']}"] = [(str(arch["stream_id"]), "ts")]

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


# ---------------------------------------------------------------- notes MDBList

def _apply_notes(raw: dict, n: dict) -> None:
    """Notes IMDb / Rotten Tomatoes / Letterboxd (MDBList) ; la note affichée devient celle d'IMDb."""
    if n.get("imdb"):
        raw["rating"] = str(n["imdb"])
        raw["rating_5based"] = round(n["imdb"] / 2, 1)
        raw["imdb"] = n["imdb"]
        raw["imdb_votes"] = n.get("imdb_votes") or 0
    for k in ("rt", "letterboxd", "metacritic"):
        if n.get(k) is not None:
            raw[k] = n[k]


# ---------------------------------------------------------------- rubriques (blocs ordonnables)

# Blocs de rubriques, dans l'ordre par défaut (modifiable dans l'onglet Rangement)
BLOCKS = {
    "vod": [("new", "Nouveautés"), ("trend", "Tendances"), ("top", "Les mieux notés"), ("platforms", "Plateformes"),
            ("provider", "Catégories du fournisseur"), ("sagas", "Sagas"), ("genres", "Genres"), ("replay", "Replays")],
    "series": [("new", "Nouveautés"), ("trend", "Tendances"), ("top", "Les mieux notées"), ("platforms", "Plateformes"),
               ("provider", "Catégories du fournisseur"), ("genres", "Genres")],
}
TOP_ID = "3003"
TOP_COUNT = 100
TOP_MIN_VOTES = 5000


def _copy(item: dict, cid: str) -> dict:
    c = dict(item)
    c["category_id"] = cid
    return c


def _cat(cid: str, name: str) -> dict:
    return {"category_id": cid, "category_name": name, "parent_id": 0}


def _uid(raw: dict) -> str:
    return str(raw.get("tmdb") or raw.get("stream_id") or raw.get("series_id"))


def _smart(items: list[dict], kind: str, date_field: str, by_cat: dict[str, set]) -> dict[str, tuple[list, list]]:
    """Blocs automatiques : {clé: (catégories, copies d'éléments)}."""
    blocks: dict[str, tuple[list, list]] = {}

    recent = sorted(items, key=lambda x: _ts(x.get(date_field)), reverse=True)[:NEW_COUNT]
    if recent and _ts(recent[0].get(date_field)):
        blocks["new"] = ([_cat(NEW_ID, "Nouveautés")], [_copy(x, NEW_ID) for x in recent])

    trending = tmdb.trending(kind)
    if trending:
        rank = {tid: i for i, tid in enumerate(trending)}
        hot = sorted((x for x in items if x.get("tmdb") in rank), key=lambda x: rank[x["tmdb"]])
        if hot:
            blocks["trend"] = ([_cat(TREND_ID, "Tendances")], [_copy(x, TREND_ID) for x in hot])

    best = sorted((x for x in items if x.get("imdb") and (x.get("imdb_votes") or 0) >= TOP_MIN_VOTES),
                  key=lambda x: x["imdb"], reverse=True)[:TOP_COUNT]
    if best:
        label = "Les mieux notés" if kind == "vod" else "Les mieux notées"
        blocks["top"] = ([_cat(TOP_ID, label)], [_copy(x, TOP_ID) for x in best])

    ranks = {k: {tid: i for i, tid in enumerate(ids)} for k, ids in platforms.titles(kind).items()}
    off, cats, extra = platforms.hidden(), [], []
    for i, key in enumerate(platforms.order()):
        if key in off:
            continue
        rank, named = ranks.get(key, {}), by_cat.get(key, set())
        mine = [x for x in items if x.get("tmdb") in rank or _uid(x) in named]
        if len(mine) < MIN_PLATFORM:
            continue
        mine.sort(key=lambda x: (rank.get(x.get("tmdb"), len(rank)), -_ts(x.get(date_field))))  # du plus au moins populaire
        cid = str(PLATFORM_BASE + i)
        cats.append(_cat(cid, f"Plateforme · {platforms.NAMES[key]}"))
        extra += [_copy(x, cid) for x in mine]
    if cats:
        blocks["platforms"] = (cats, extra)

    if kind == "vod":
        sagas: dict[str, list] = {}
        for x in items:
            if x.get("collection"):
                sagas.setdefault(x["collection"], []).append(x)
        cats, extra = [], []
        for i, name in enumerate(sorted(n for n, v in sagas.items() if len(v) >= MIN_SAGA)):
            cid = str(SAGA_BASE + i)
            cats.append(_cat(cid, f"Saga · {name}"))
            extra += [_copy(x, cid) for x in sorted(sagas[name], key=lambda x: x.get("releaseDate") or "")]
        if cats:
            blocks["sagas"] = (cats, extra)

    genres: dict[str, list] = {}
    for x in items:
        for g in filter(None, (s.strip() for s in str(x.get("genre") or "").split(","))):
            genres.setdefault(g, []).append(x)
    cats, extra = [], []
    for i, name in enumerate(sorted(n for n, v in genres.items() if len(v) >= MIN_GENRE)):
        cid = str(GENRE_BASE + i)
        cats.append(_cat(cid, f"Genre · {name}"))
        extra += [_copy(x, cid) for x in sorted(genres[name], key=_sort_key)]
    if cats:
        blocks["genres"] = (cats, extra)
    return blocks


def _assemble(kind: str, blocks: dict[str, tuple[list, list]]) -> tuple[list, list]:
    """Assemble les blocs selon l'ordre choisi ; les blocs masqués disparaissent (catégories et éléments)."""
    hidden = set(settings.get("rubriques", {}).get(kind, {}).get("masques", []))
    cats, items = [], []
    for k in block_order(kind):
        if k in blocks and k not in hidden:
            cats += blocks[k][0]
            items += blocks[k][1]
    return cats, items


def block_order(kind: str) -> list[str]:
    """Ordre choisi ; une rubrique apparue depuis se place juste après sa voisine habituelle."""
    default = [k for k, _ in BLOCKS[kind]]
    out = [k for k in settings.get("rubriques", {}).get(kind, {}).get("ordre", []) if k in default]
    for i, k in enumerate(default):
        if k not in out:
            out.insert(out.index(default[i - 1]) + 1 if i else 0, k)
    return out


def block_names(kind: str) -> list[tuple[str, str]]:
    return BLOCKS[kind]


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


def _provider_block(base: list[dict], cat_names: dict) -> tuple[list, list]:
    cats = [
        _cat(cid, name) for cid, name in sorted(cat_names.items(), key=lambda c: c[1])
        if any(str(f.get("category_id")) == str(cid) for f in base)
    ]
    return cats, base


def _vod(conn, fiches: dict, notes: dict) -> tuple[list, list, dict]:
    films, replays, cat_names, by_cat = [], {}, {}, {}

    for r in _rows(conn, "vod"):
        raw = _load(r)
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
            n = notes.get(("vod", str(t["tmdb_id"])))
            if n:
                _apply_notes(raw, n)
        else:
            raw["name"] = rules.display_name(r["name"])
        cat_names[r["category_id"]] = cat_name
        for k in platforms.from_category(cat_name):
            by_cat.setdefault(k, set()).add(_uid(raw))
        films.append((rules.quality(r["name"]), raw.get("container_extension") or "mp4", raw))

    films, variants = _dedup(films)
    films.sort(key=_sort_key)
    blocks = _smart(films, "vod", "added", by_cat)
    blocks["provider"] = _provider_block(films, cat_names)

    # Replays : une catégorie par chaîne, du plus récent au plus ancien
    cats, items = [], []
    for i, channel in enumerate(sorted(replays), 1):
        cid = str(REPLAY_BASE + i)
        cats.append(_cat(cid, f"Replay · {channel}"))
        for _, raw in sorted(replays[channel], key=lambda e: (e[0], e[1].get("name", "")), reverse=True):
            raw["category_id"] = cid
            items.append(raw)
    if cats:
        blocks["replay"] = (cats, items)

    cats, items = _assemble("vod", blocks)
    return cats, items, variants


# ---------------------------------------------------------------- séries

def _series(conn, fiches: dict, notes: dict) -> tuple[list, list, dict]:
    series, cat_names, by_cat = [], {}, {}
    for r in _rows(conn, "series"):
        raw = _load(r)
        t = fiches.get(("series", r["id"]))
        if t:
            _apply_tmdb(raw, t, r["name"])
            n = notes.get(("series", str(t["tmdb_id"])))
            if n:
                _apply_notes(raw, n)
        else:
            raw["name"] = rules.display_name(r["name"])
        cat_names[r["category_id"]] = r["cat_name"] or ""
        for k in platforms.from_category(r["cat_name"] or ""):
            by_cat.setdefault(k, set()).add(_uid(raw))
        series.append((rules.quality(r["name"]), "", raw))

    series, _ = _dedup(series)
    series.sort(key=_sort_key)
    blocks = _smart(series, "series", "last_modified", by_cat)
    blocks["provider"] = _provider_block(series, cat_names)
    cats, items = _assemble("series", blocks)
    return cats, items, {}


def build() -> dict[str, tuple[list, list, dict]]:
    fiches = tmdb.load_all()
    notes = mdblist.load_all()
    with db.session() as conn:
        return {
            "live": _live(conn),
            "vod": _vod(conn, fiches, notes),
            "series": _series(conn, fiches, notes),
        }
