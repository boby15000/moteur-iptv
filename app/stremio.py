"""Addon Stremio / Nuvio : les chaînes du direct seulement (ni films, ni séries, ni radios).

Adresse à coller dans Nuvio :  {PUBLIC_URL}/stremio/<identifiant>/<mot de passe>/manifest.json
Chaque profil a la sienne (un profil enfant ne voit que ses chaînes).
La lecture passe par le moteur (/live/...), donc avec la bascule entre versions et abonnements.
"""
import datetime as dt
import gzip
import os
import threading
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from . import cache, config, epg, rules

router = APIRouter()
auth = None  # fonction de connexion des profils, donnée par main.py

PREFIX = "moteur:"
PAGE = 100


def _json(data, status=200):
    # Stremio et Nuvio exigent l'accès depuis n'importe quelle origine
    return JSONResponse(data, status_code=status, headers={
        "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*", "Cache-Control": "max-age=300"})


def _channels(profile: dict) -> tuple[list, list]:
    cats, items = cache.structured("live", profile["identifiant"])
    radio = rules.GROUP_ID.get("Radios")
    cats = [c for c in cats if str(c["category_id"]) != str(radio)]
    items = [it for it in items if str(it.get("category_id")) != str(radio) and it.get("stream_type") != "radio_streams"]
    return cats, items


# ---------------------------------------------------------------- guide TV : en ce moment / ensuite

_guide = {"mtime": 0, "data": {}}
_guide_lock = threading.Lock()


def _when(v: str) -> float:
    try:
        return dt.datetime.strptime(v.strip(), "%Y%m%d%H%M%S %z").timestamp()
    except (ValueError, AttributeError):
        return 0


def _programmes() -> dict:
    """Programmes des prochaines 24 h par chaîne, relus quand le guide change."""
    path = epg.path()
    if not os.path.exists(path):
        return {}
    with _guide_lock:
        mtime = os.path.getmtime(path)
        if mtime != _guide["mtime"]:
            now, data = time.time(), {}
            with gzip.open(path, "rb") as f:
                for _, el in ET.iterparse(f):
                    if el.tag == "programme":
                        start, stop = _when(el.get("start", "")), _when(el.get("stop", ""))
                        if stop > now and start < now + 86400:
                            t = el.find("title")
                            data.setdefault(el.get("channel", ""), []).append(
                                (start, stop, (t.text or "").strip() if t is not None else ""))
                        el.clear()
            for v in data.values():
                v.sort()
            _guide.update(mtime=mtime, data=data)
        return _guide["data"]


def _now_next(epg_id: str) -> tuple[str, str]:
    now = time.time()
    progs = [p for p in _programmes().get(str(epg_id or ""), []) if p[1] > now]
    hm = lambda ts: time.strftime("%H:%M", time.localtime(ts))
    cur = next((p for p in progs if p[0] <= now), None)
    nxt = next((p for p in progs if p[0] > now), None)
    return (f"En ce moment : {cur[2]} (jusqu'à {hm(cur[1])})" if cur else "",
            f"Ensuite : {nxt[2]} à {hm(nxt[0])}" if nxt else "")


# ---------------------------------------------------------------- addon

def _meta(it: dict, cat_name: str, full: bool = False) -> dict:
    m = {"id": f"{PREFIX}{it['stream_id']}", "type": "tv", "name": it.get("name", ""),
         "poster": it.get("stream_icon") or "", "posterShape": "square", "logo": it.get("stream_icon") or "",
         "genres": [cat_name] if cat_name else []}
    if full:
        now, nxt = _now_next(it.get("epg_channel_id"))
        m["description"] = "\n".join(x for x in (now, nxt) if x) or cat_name
        m["background"] = it.get("stream_icon") or ""
    return m


def _login(user: str, pwd: str):
    return auth(unquote(user), unquote(pwd)) if auth else None


@router.get("/stremio/{user}/{pwd}/manifest.json")
async def manifest(user: str, pwd: str):
    p = _login(user, pwd)
    if not p:
        return _json({"error": "Accès refusé"}, 401)
    cats, _ = _channels(p)
    catalogs = [{"type": "tv", "id": "moteur-tout", "name": "Toutes les chaînes",
                 "extra": [{"name": "search"}, {"name": "skip"}]}]
    catalogs += [{"type": "tv", "id": f"moteur-{c['category_id']}", "name": c["category_name"],
                  "extra": [{"name": "skip"}]} for c in cats]
    return _json({
        "id": "fr.fourgheon.moteur-iptv" + (f".{p['identifiant']}" if p["identifiant"] else ""),
        "version": "1.0.0" if config.VERSION == "dev" else config.VERSION,
        "name": "Moteur IPTV — Direct",
        "description": "Tes chaînes TV du moteur IPTV (direct seulement), rangées et avec logos.",
        "resources": ["catalog", "meta", "stream"],
        "types": ["tv"],
        "idPrefixes": [PREFIX],
        "catalogs": catalogs,
        "behaviorHints": {"configurable": False},
    })


def _extra(extra: str) -> dict:
    out = {}
    for part in (extra or "").split("&"):
        k, _, v = part.partition("=")
        if k:
            out[k] = unquote(v)
    return out


async def _catalog(user, pwd, cid, extra=""):
    p = _login(user, pwd)
    if not p:
        return _json({"metas": []}, 401)
    cats, items = _channels(p)
    names = {str(c["category_id"]): c["category_name"] for c in cats}
    ex = _extra(extra.removesuffix(".json"))
    gid = cid.removeprefix("moteur-")
    if gid != "tout":
        items = [it for it in items if str(it.get("category_id")) == gid]
    if ex.get("search"):
        q = rules.norm(ex["search"])
        items = [it for it in items if q in rules.norm(it.get("name", ""))]
    skip = int(ex.get("skip") or 0) if str(ex.get("skip") or "0").isdigit() else 0
    page = items[skip:skip + PAGE]
    return _json({"metas": [_meta(it, names.get(str(it.get("category_id")), "")) for it in page]})


@router.get("/stremio/{user}/{pwd}/catalog/tv/{cid}.json")
async def catalog(user: str, pwd: str, cid: str):
    return await _catalog(user, pwd, cid)


@router.get("/stremio/{user}/{pwd}/catalog/tv/{cid}/{extra}")
async def catalog_extra(user: str, pwd: str, cid: str, extra: str):
    return await _catalog(user, pwd, cid, extra)


def _find(p: dict, mid: str):
    sid = mid.removesuffix(".json").removeprefix(PREFIX)
    cats, items = _channels(p)
    names = {str(c["category_id"]): c["category_name"] for c in cats}
    it = next((it for it in items if str(it.get("stream_id")) == sid), None)
    return it, names.get(str(it.get("category_id")), "") if it else ""


@router.get("/stremio/{user}/{pwd}/meta/tv/{mid}")
async def meta(user: str, pwd: str, mid: str):
    p = _login(user, pwd)
    if not p:
        return _json({"meta": None}, 401)
    it, cat = _find(p, mid)
    return _json({"meta": _meta(it, cat, full=True) if it else None}, 200 if it else 404)


@router.get("/stremio/{user}/{pwd}/stream/tv/{mid}")
async def stream(user: str, pwd: str, mid: str):
    p = _login(user, pwd)
    if not p:
        return _json({"streams": []}, 401)
    it, _ = _find(p, mid)
    if not it:
        return _json({"streams": []}, 404)
    base = f"{config.PUBLIC_URL}/live/{quote(p['user'], safe='')}/{quote(p['pass'], safe='')}/"
    now, _ = _now_next(it.get("epg_channel_id"))
    versions = it.get("qualites") or [{"stream_id": it["stream_id"], "qualite": it.get("qualite") or "Standard"}]
    streams = []
    # Une ligne par qualité (la qualité par défaut d'abord), en HLS ; puis les mêmes en TS en secours
    order = ["4K", "Full HD", "HD", "Standard", "SD"]  # affichées de la meilleure à la plus légère
    versions = sorted(versions, key=lambda v: next((k for k, q in enumerate(order) if v["qualite"].startswith(q)), 9))
    for fmt, note in (("m3u8", ""), ("ts", " · TS (si la ligne HLS ne marche pas)")):
        for v in versions:
            label = v["qualite"] + (f" · {v['abonnement']}" if v.get("abonnement") else "")
            streams.append({"name": f"Moteur IPTV\n{v['qualite']}",
                            "title": f"{it.get('name', '')} — {label}{note}" + (f"\n{now}" if now else ""),
                            "url": f"{base}{v['stream_id']}.{fmt}", "behaviorHints": {"notWebReady": True}})
    return _json({"streams": streams})


def url_for(user: str, pwd: str) -> str:
    return f"{config.PUBLIC_URL}/stremio/{quote(user, safe='')}/{quote(pwd, safe='')}/manifest.json"
