"""Addon Stremio / Nuvio : les chaînes du direct seulement (ni films, ni séries, ni radios).

Adresse à coller dans Nuvio :  {PUBLIC_URL}/stremio/<identifiant>/<mot de passe>/manifest.json
Chaque profil a la sienne (un profil enfant ne voit que ses chaînes).
La lecture passe par le moteur (/live/...), donc avec la bascule entre versions et abonnements.
"""
import datetime as dt
import gzip
import hashlib
import io
import os
import threading
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response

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

def _poster_url(it: dict, kind: str = "affiche") -> str:
    v = hashlib.sha1(f"{it.get('stream_icon')}|{it.get('name')}|{POSTER_V}".encode()).hexdigest()[:8]
    return f"{config.PUBLIC_URL}/stremio/{kind}/{it['stream_id']}.png?v={v}"


def _meta(it: dict, cat_name: str, full: bool = False) -> dict:
    poster = _poster_url(it)
    m = {"id": f"{PREFIX}{it['stream_id']}", "type": "tv", "name": it.get("name", ""),
         "poster": poster, "posterShape": "landscape", "genres": [cat_name] if cat_name else []}
    if full:
        now, nxt = _now_next(it.get("epg_channel_id"))
        m["description"] = "\n".join(x for x in (now, nxt) if x) or cat_name
        # Fond d'écran de la fiche : grand format, logo petit et centré, pour rester entier
        # quand Nuvio le recadre (portrait comme paysage). Pas de « logo » en plus : il ferait doublon.
        m["background"] = _poster_url(it, "fond")
    return m


# ---------------------------------------------------------------- affiches : logo centré sur un fond propre

POSTER_V = 1
_dir = os.path.join(os.path.dirname(config.DB_PATH) or ".", "affiches")


def _fetch_logo(url: str):
    import httpx
    from PIL import Image
    try:
        r = httpx.get(url, timeout=10, follow_redirects=True, headers={"User-Agent": "moteur-iptv"})
        r.raise_for_status()
        img = Image.open(io.BytesIO(r.content))
        img.load()
        return img.convert("RGBA")
    except Exception:
        return None


# Formats : affiche des listes (paysage), et fond d'écran de la fiche (logo dans la zone visible
# même recadrée en portrait : au centre, un peu au-dessus du milieu, à l'abri du texte en bas)
FORMATS = {"affiche": (640, 360, 0.62, 0.56, 0.5), "fond": (1920, 1080, 0.17, 0.2, 0.4)}


def _render(it: dict, fmt: str = "affiche") -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    W, H, fw, fh, fy = FORMATS[fmt]
    logo = _fetch_logo(it["stream_icon"]) if it.get("stream_icon") else None
    if logo:
        bbox = logo.getbbox()  # retire les bords vides
        if bbox:
            logo = logo.crop(bbox)
        # Logo sombre : fond clair ; logo clair ou en couleur : fond sombre
        px = [p for p in logo.resize((40, 40)).getdata() if p[3] > 128]
        lum = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b, _ in px) / (255 * len(px)) if px else 0.5
        opaque = len(px) > 0.95 * 1600
        light = lum < 0.35 and not opaque
    else:
        light = False
    panel = light and fmt == "fond"  # fond d'écran : toujours sombre, logo sombre posé sur un cadre clair
    if panel:
        light = False
    top, bottom = ((236, 240, 245), (206, 213, 224)) if light else ((38, 48, 66), (16, 21, 30))
    bg = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(bg)
    for y in range(H):  # dégradé vertical
        t = y / (H - 1)
        d.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    if logo:
        box_w, box_h = int(W * fw), int(H * fh)
        scale = min(box_w / logo.width, box_h / logo.height)
        logo = logo.resize((max(1, int(logo.width * scale)), max(1, int(logo.height * scale))), Image.LANCZOS)
        if panel:
            x0, y0, pad = (W - logo.width) // 2, int(H * fy - logo.height / 2), int(H * 0.035)
            d.rounded_rectangle((x0 - pad, y0 - pad, x0 + logo.width + pad, y0 + logo.height + pad),
                                radius=pad, fill=(232, 236, 242))
        bg.paste(logo, ((W - logo.width) // 2, int(H * fy - logo.height / 2)), logo)
    else:  # pas de logo : le nom en grand
        name = it.get("name", "")
        k = W / 640 * (0.45 if fmt == "fond" else 1)
        size = int((64 if len(name) < 12 else 46 if len(name) < 20 else 34) * k)
        font = ImageFont.load_default(size=size)
        tw = d.textlength(name, font=font)
        d.text(((W - tw) / 2, H * fy - size / 2 - 6), name, font=font, fill=(235, 240, 248))
    out = io.BytesIO()
    bg.save(out, "PNG")
    return out.getvalue()


@router.get("/stremio/fond/{sid}.png")
async def background(sid: str):
    return await poster(sid, "fond")


@router.get("/stremio/affiche/{sid}.png")
async def poster(sid: str, fmt: str = "affiche"):
    import asyncio
    _, items = cache.structured("live", "")
    it = next((x for x in items if str(x.get("stream_id")) == sid), None)
    if not it:
        return Response(status_code=404)
    os.makedirs(_dir, exist_ok=True)
    fmt = fmt if fmt in FORMATS else "affiche"
    key = hashlib.sha1(f"{it.get('stream_icon')}|{it.get('name')}|{POSTER_V}|{fmt}".encode()).hexdigest()
    path = os.path.join(_dir, key + ".png")
    if not os.path.exists(path):
        data = await asyncio.to_thread(_render, it, fmt)
        with open(path + ".tmp", "wb") as f:
            f.write(data)
        os.replace(path + ".tmp", path)
    with open(path, "rb") as f:
        return Response(f.read(), media_type="image/png", headers={
            "Cache-Control": "public, max-age=604800", "Access-Control-Allow-Origin": "*"})


def _login(user: str, pwd: str):
    return auth(unquote(user), unquote(pwd)) if auth else None


@router.get("/stremio/{user}/{pwd}/manifest.json")
async def manifest(user: str, pwd: str):
    p = _login(user, pwd)
    if not p:
        return _json({"error": "Accès refusé"}, 401)
    cats, _ = _channels(p)
    # Un seul dossier « Les Chaînes » (une seule rangée sur l'accueil de Nuvio) ; les groupes en filtre
    catalogs = [{"type": "tv", "id": "moteur-chaines", "name": "Les Chaînes",
                 "genres": [c["category_name"] for c in cats],
                 "extra": [{"name": "genre", "options": [c["category_name"] for c in cats]},
                           {"name": "search"}, {"name": "skip"}]}]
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
    if ex.get("genre"):  # groupe choisi dans « Les Chaînes »
        gid = next((str(c["category_id"]) for c in cats if c["category_name"] == ex["genre"]), "?")
    if gid not in ("tout", "chaines"):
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
    from . import provider
    order = ["4K", "Full HD", "HD", "Standard", "SD"]  # affichées de la meilleure à la plus légère
    versions = sorted(versions, key=lambda v: next((k for k, q in enumerate(order) if v["qualite"].startswith(q)), 9))
    # Format TS seulement : le fournisseur refuse le HLS (.m3u8) avec une erreur 405 (vu au diagnostic).
    # Lien direct du fournisseur d'abord : le lecteur de Nuvio refuse souvent de passer d'une adresse
    # https (le moteur) à une adresse http (le fournisseur). Le lien par le moteur reste en secours.
    for fmt, note, direct in (("ts", "", True), ("ts", " · par le moteur", False)):
        for v in versions:
            label = v["qualite"] + (f" · {v['abonnement']}" if v.get("abonnement") else "")
            url = provider.stream_url("live", f"{v['stream_id']}.{fmt}") if direct else f"{base}{v['stream_id']}.{fmt}"
            streams.append({"name": f"Moteur IPTV\n{v['qualite']}",
                            "title": f"{it.get('name', '')} — {label}{note}" + (f"\n{now}" if now else ""),
                            "url": url, "behaviorHints": {"notWebReady": True}})
    return _json({"streams": streams})


def url_for(user: str, pwd: str) -> str:
    return f"{config.PUBLIC_URL}/stremio/{quote(user, safe='')}/{quote(pwd, safe='')}/manifest.json"
