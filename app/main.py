"""moteur-iptv : API compatible Xtream qui sert un catalogue nettoyé.

Les applis se connectent ici ; les flux vidéo sont redirigés (302)
directement vers le fournisseur, rien ne transite par le NAS.
"""
import asyncio
import datetime as dt
import gzip
import json
import logging
import os
import shutil
from contextlib import asynccontextmanager
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import FastAPI, Request
from starlette.background import BackgroundTask
from fastapi.responses import (
    FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse,
)

from . import (
    admin, alerts, cache, checker, config, db, epg, extras, health, mdblist, mirror, platforms, profiles, provider, refdata, reports,
    settings, sources, stremio, sync, tmdb,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
for _h in logging.getLogger().handlers:
    _h.addFilter(provider.RedactFilter())  # jamais les codes du fournisseur dans les journaux
log = logging.getLogger("moteur")


# ---------------------------------------------------------------- planif (NAS)

async def _scheduler():
    if db.get_meta("last_sync") is None:
        await _safe_sync()
    if db.get_meta("guide_replay") != "2":  # mise à jour : guide refait une fois tout de suite (replay)
        with db.session() as conn:
            db.set_meta(conn, "guide_replay", "2")
        try:
            await asyncio.to_thread(cache.rebuild)
            log.info("Guide TV terminé : %s", await asyncio.to_thread(epg.build))
        except Exception:
            log.exception("Échec : guide TV")
    if platforms.last_update() == 0:  # première fois : sans attendre la nuit
        try:
            log.info("Plateformes terminé : %s", await asyncio.to_thread(platforms.run))
        except Exception:
            log.exception("Échec : plateformes")
    while True:
        now = dt.datetime.now()
        target = now.replace(hour=config.SYNC_HOUR, minute=0, second=0, microsecond=0)
        if target <= now:
            target += dt.timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        await _safe_sync()


SYNC_RETRIES = (20, 60)  # minutes : si la synchro échoue, nouveaux essais plus tard dans la nuit


async def _safe_sync():
    for attempt in range(len(SYNC_RETRIES) + 1):
        try:
            stats = await asyncio.to_thread(sync.run)
            log.info("Synchro terminée : %s", stats)
            alerts.clear("fournisseur")
            break
        except Exception as e:
            log.warning("Échec de la synchro (essai %d) : %s", attempt + 1, provider.redact(e))
            if attempt < len(SYNC_RETRIES):
                await asyncio.sleep(SYNC_RETRIES[attempt] * 60)
                continue
            alerts.send("fournisseur", "Synchro IPTV impossible",
                        f"Après 3 essais, le fournisseur refuse toujours : {e}. "
                        "Le catalogue d'hier reste en place ; nouvel essai la nuit prochaine.", 6)
            return
    for name, fn in (("Guide TV", epg.build), ("TMDB", tmdb.run), ("Plateformes", platforms.run), ("MDBList", mdblist.run),
                     ("Souhaits", extras.check_wishes)):
        try:
            stats = await asyncio.to_thread(fn)
            log.info("%s terminé : %s", name, stats)
        except Exception:
            log.exception("Échec : %s", name)


async def _check_scheduler():
    """Toutes les 10 min : état du fournisseur, sauvegarde du jour, rapport du lundi, tests de nuit."""
    while True:
        for name, fn in (("État du fournisseur", health.poll), ("Autres abonnements", sources.poll_extras),
                         ("Sauvegarde", extras.daily_backup),
                         ("Rapport", extras.weekly_report)):
            try:
                await asyncio.to_thread(fn)
            except Exception:
                log.exception("Échec : %s", name)
        try:
            if await asyncio.to_thread(health.retry_due):
                asyncio.create_task(_safe_sync())  # débloqué : synchro tout de suite
        except Exception:
            log.exception("Échec : vérification du blocage")
        try:
            await asyncio.to_thread(cache.rebuild_if_pending)
        except Exception:
            log.exception("Échec : reconstruction du catalogue")
        await asyncio.sleep(600)
        if config.TESTS_NUIT and checker.in_window():
            try:
                stats = await asyncio.to_thread(checker.run)
                log.info("Tests terminés : %s", stats)
            except Exception:
                log.exception("Échec des tests")


# ---------------------------------------------------------------- planif (miroir VPS)

async def _mirror_loop():
    while True:
        await asyncio.to_thread(mirror.pull)
        await asyncio.sleep(config.MIRROR_MINUTES * 60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    tmdb.init()
    mdblist.init()
    settings.load()
    refdata.load()
    await asyncio.to_thread(cache.rebuild)
    if config.MODE == "miroir":
        tasks = [asyncio.create_task(_mirror_loop())]
    else:
        tasks = [asyncio.create_task(_scheduler()), asyncio.create_task(_check_scheduler())]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="moteur-iptv", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(admin.router)
stremio.auth = lambda u, p: _profile(u, p)  # _profile est défini plus bas
app.include_router(stremio.router)


@app.get("/", include_in_schema=False)
async def home():
    return RedirectResponse("/reglages", status_code=302)


# ---------------------------------------------------------------- identifiants / profils

def _profile(username: str | None, password: str | None) -> dict | None:
    """Profil principal (identifiants du .env) ou profil secondaire (page de réglages)."""
    if username == config.MOTEUR_USER and password == config.MOTEUR_PASS:
        return {"identifiant": "", "admin": True, "user": username, "pass": password}
    for p in profiles.all_profiles():
        if username == p["identifiant"] and password == p["mot_de_passe"]:
            return {"identifiant": p["identifiant"], "admin": False, "user": username, "pass": password}
    return None


def _is_admin(username: str, password: str) -> bool:
    p = _profile(username, password)
    return bool(p and p["admin"])


def _server_info() -> dict:
    u = urlparse(config.PUBLIC_URL)
    https = u.scheme == "https"
    port = str(u.port or (443 if https else 80))
    return {
        "url": u.hostname,
        "port": port if not https else "80",
        "https_port": port if https else "443",
        "server_protocol": u.scheme,
        "rtmp_port": "0",
        "timezone": "Europe/Paris",
        "timestamp_now": int(dt.datetime.now().timestamp()),
        "time_now": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _user_info(profile: dict) -> dict:
    info = json.loads(db.get_meta("user_info", "{}") or "{}")
    info.update({
        "username": profile["user"],
        "password": profile["pass"],
        "auth": 1,
        "message": "moteur-iptv",
    })
    info.setdefault("status", "Active")
    return info


# ---------------------------------------------------------------- API Xtream

LISTS = {
    "get_live_categories": ("categories", "live"),
    "get_vod_categories": ("categories", "vod"),
    "get_series_categories": ("categories", "series"),
    "get_live_streams": ("streams", "live"),
    "get_vod_streams": ("streams", "vod"),
    "get_series": ("streams", "series"),
}

# Actions transmises au fournisseur (fiches enrichies par TMDB)
PASSTHROUGH = {"get_vod_info", "get_series_info", "get_short_epg", "get_simple_data_table"}


def _gzip_ok(request: Request) -> bool:
    return "gzip" in request.headers.get("accept-encoding", "")


def _renumber(src: int, resp) -> None:
    """Fiche d'un abonnement supplémentaire : ses numéros (film, épisodes) passent en numéros du moteur."""
    if not isinstance(resp, dict):
        return
    md = resp.get("movie_data")
    if isinstance(md, dict) and md.get("stream_id") is not None:
        md["stream_id"] = provider.gidv(src, md["stream_id"])
    eps = resp.get("episodes")
    seasons = eps.values() if isinstance(eps, dict) else eps if isinstance(eps, list) else []
    for season in seasons:
        for ep in season or []:
            if isinstance(ep, dict) and ep.get("id") is not None:
                ep["id"] = provider.gidv(src, ep["id"])


@app.api_route("/player_api.php", methods=["GET", "POST"])
async def player_api(request: Request):
    p = dict(request.query_params)
    if request.method == "POST":
        p.update(dict(await request.form()))

    profile = _profile(p.get("username"), p.get("password"))
    if not profile:
        return JSONResponse({"user_info": {"auth": 0}})
    pid = profile["identifiant"]

    action = p.get("action")
    if not action:
        return {"user_info": _user_info(profile), "server_info": _server_info()}

    if action in LISTS:
        what, kind = LISTS[action]
        await asyncio.to_thread(cache.ensure, pid)
        if what == "categories":
            raw, gz = cache.get(("cat", kind, pid))
        elif p.get("leger") == "1" and kind in cache.LIGHT_FIELDS:  # IPTVNFO : catalogue sans répétitions
            raw, gz = cache.get(("light", kind, pid))
        else:
            raw, gz = cache.get(("list", kind, p.get("category_id") or None, pid))
        if _gzip_ok(request):
            return Response(gz, media_type="application/json", headers={"Content-Encoding": "gzip"})
        return Response(raw, media_type="application/json")

    if action in PASSTHROUGH:
        extra = {k: v for k, v in p.items() if k not in ("username", "password", "action")}
        if extra.get("stream_id"):
            extra["stream_id"] = cache.archive_id(str(extra["stream_id"]))
        # numéro vu par les applis -> abonnement et numéro chez ce fournisseur
        src = 0
        for k in ("vod_id", "series_id", "stream_id"):
            if extra.get(k):
                src, extra[k] = provider.split(extra[k])
        b = health.blocked()
        if not src and b and not b.get("action"):  # accès bloqué : inutile d'insister (ça prolonge le blocage)
            return JSONResponse({"error": "Fournisseur momentanément bloqué"}, status_code=503)
        try:
            resp = await provider.aget(action, src=src, **extra)
        except httpx.HTTPStatusError as e:
            if e.response.status_code in health.BLOCK_CODES:
                health.record("fiches", e.response.status_code)
            return JSONResponse({"error": f"Fournisseur : HTTP {e.response.status_code}"}, status_code=502)
        if src:
            _renumber(src, resp)
        if action == "get_vod_info" and p.get("vod_id"):
            reports.harvest("vod", str(p["vod_id"]), resp)
            return tmdb.enrich_vod_info(p["vod_id"], resp)
        if action == "get_series_info" and p.get("series_id"):
            reports.harvest("series", str(p["series_id"]), resp)
            return await asyncio.to_thread(tmdb.enrich_series_info, p["series_id"], resp)
        return resp

    return JSONResponse([], status_code=200)


@app.get("/xmltv.php")
async def xmltv(request: Request, username: str = "", password: str = ""):
    if not _profile(username, password):
        return PlainTextResponse("Accès refusé", status_code=401)
    if epg.available():
        if _gzip_ok(request):
            return FileResponse(epg.path(), media_type="application/xml",
                                headers={"Content-Encoding": "gzip"})

        def unzip():
            with gzip.open(epg.path(), "rb") as f:
                while chunk := f.read(65536):
                    yield chunk
        return StreamingResponse(unzip(), media_type="application/xml")
    url = f"{config.PROVIDER_URL}/xmltv.php?username={config.PROVIDER_USER}&password={config.PROVIDER_PASS}"
    return RedirectResponse(url, status_code=302)


@app.get("/get.php")
async def m3u(username: str = "", password: str = ""):
    """Playlist M3U (chaînes + films du profil)."""
    profile = _profile(username, password)
    if not profile:
        return PlainTextResponse("Accès refusé", status_code=401)

    base = config.PUBLIC_URL
    lines = [f'#EXTM3U url-tvg="{base}/xmltv.php?username={username}&password={password}"']
    for kind in ("live", "vod"):
        cats, items = cache.structured(kind, profile["identifiant"])
        names = {str(c["category_id"]): c["category_name"] for c in cats}
        for it in items:
            sid = it.get("stream_id")
            if kind == "live":
                url = f"{base}/live/{username}/{password}/{sid}.ts"
            else:
                ext = it.get("container_extension") or "mp4"
                url = f"{base}/movie/{username}/{password}/{sid}.{ext}"
            name = str(it.get("name", "")).replace(",", " ")
            lines.append(
                f'#EXTINF:-1 tvg-id="{it.get("epg_channel_id") or ""}" tvg-name="{name}" '
                f'tvg-logo="{it.get("stream_icon") or ""}" '
                f'group-title="{names.get(str(it.get("category_id")), "")}",{name}'
            )
            lines.append(url)

    return PlainTextResponse("\n".join(lines) + "\n", media_type="audio/x-mpegurl")


# ---------------------------------------------------------------- flux (302 + bascule)

def _radio(stream_file: str) -> str | None:
    try:
        sid = int(stream_file.split(".")[0])
    except ValueError:
        return None
    return refdata.radio_url(sid) if refdata.RADIO_BASE <= sid < provider.BASE else None


async def _responds(client: httpx.AsyncClient, url: str, kind: str) -> bool:
    headers = {"Range": "bytes=0-1023"} if kind == "movie" else {}
    try:
        async with client.stream("GET", url, headers=headers) as r:
            if r.status_code in health.BLOCK_CODES:
                health.record("zapping", r.status_code)
                raise PermissionError
            if r.status_code >= 400:
                return False
            async for chunk in r.aiter_bytes():
                return bool(chunk)
    except PermissionError:
        raise
    except Exception:
        return False
    return False


async def _target(kind: str, stream_file: str) -> str:
    """URL du fournisseur : la meilleure version qui répond (sinon la première)."""
    sid, _, ext = stream_file.partition(".")
    versions = cache.variants(kind, sid) if kind in ("live", "movie") else []
    if not versions:
        return provider.stream_url(kind, stream_file)
    if len({provider.split(v[0])[0] for v in versions}) > 1:  # plusieurs abonnements : ceux qui bloquent en dernier
        bad = {n for n in {provider.split(v[0])[0] for v in versions} if sources.blocked(n)} | sources.inactive()
        versions = sorted(versions, key=lambda v: provider.split(v[0])[0] in bad)

    def url(v):  # en direct on garde l'extension demandée par l'appli (ts / m3u8)
        return provider.stream_url(kind, f"{v[0]}.{ext or v[1]}" if kind == "live" else f"{v[0]}.{v[1]}")

    if health.zap_check_allowed():
        timeout = httpx.Timeout(3.0, connect=2.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            for v in versions:
                try:
                    if await _responds(client, url(v), kind):
                        return url(v)
                except PermissionError:  # refus du fournisseur : inutile d'insister sur les autres versions
                    break
    return url(versions[0])


@app.api_route("/timeshift/{username}/{password}/{duration}/{start}/{stream_file}", methods=["GET", "HEAD"])
async def timeshift(username: str, password: str, duration: str, start: str, stream_file: str):
    """Replay (catch-up) : redirigé tel quel vers le fournisseur."""
    if not _profile(username, password):
        return PlainTextResponse("Accès refusé", status_code=401)
    n, f = _arch_file(stream_file)
    url, user, pwd = provider.base_url(n)
    return RedirectResponse(f"{url}/timeshift/{user}/{pwd}/{duration}/{start}/{f}", status_code=302)


def _arch_file(stream_file: str) -> tuple[int, str]:
    """(abonnement, fichier chez ce fournisseur) de la version de la chaîne qui a le replay."""
    sid, dot, ext = stream_file.partition(".")
    n, raw = provider.split(cache.archive_id(sid))
    return n, raw + dot + ext


@app.api_route("/streaming/timeshift.php", methods=["GET", "HEAD"])
async def timeshift_php(request: Request):
    p = dict(request.query_params)
    if not _profile(p.get("username"), p.get("password")):
        return PlainTextResponse("Accès refusé", status_code=401)
    n = 0
    if p.get("stream"):
        n, p["stream"] = _arch_file(p["stream"])
    url, user, pwd = provider.base_url(n)
    p.update({"username": user, "password": pwd})
    return RedirectResponse(f"{url}/streaming/timeshift.php?{urlencode(p)}", status_code=302)


def _head(stream_file: str) -> Response:
    """Vérification du lien (HEAD) : le moteur répond lui-même, sans ouvrir de connexion chez le fournisseur."""
    ext = stream_file.rsplit(".", 1)[-1].lower()
    kind = {"m3u8": "application/vnd.apple.mpegurl", "ts": "video/mp2t", "mp4": "video/mp4",
            "mkv": "video/x-matroska"}.get(ext, "application/octet-stream")
    return Response(status_code=200, media_type=kind)


@app.api_route("/{kind}/{username}/{password}/{stream_file}", methods=["GET", "HEAD"])  # HEAD : certains lecteurs (Nuvio) vérifient le lien avant
async def stream(request: Request, kind: str, username: str, password: str, stream_file: str):
    if kind not in ("live", "movie", "series", "timeshift"):
        return PlainTextResponse("Introuvable", status_code=404)
    if not _profile(username, password):
        return PlainTextResponse("Accès refusé", status_code=401)
    if request.method == "HEAD":
        return _head(stream_file)
    radio = _radio(stream_file)
    if radio:
        return RedirectResponse(radio, status_code=302)
    return RedirectResponse(await _target(kind, stream_file), status_code=302)


@app.api_route("/{username}/{password}/{stream_file}", methods=["GET", "HEAD"])
async def stream_short(request: Request, username: str, password: str, stream_file: str):
    """Forme courte utilisée par certaines applis pour le direct."""
    if not _profile(username, password):
        return PlainTextResponse("Accès refusé", status_code=401)
    if request.method == "HEAD":
        return _head(stream_file)
    radio = _radio(stream_file)
    if radio:
        return RedirectResponse(radio, status_code=302)
    return RedirectResponse(await _target("live", stream_file), status_code=302)


# ---------------------------------------------------------------- profils partagés avec IPTVNFO

@app.api_route("/api/profils", methods=["GET", "POST"])
async def shared_profiles(request: Request, username: str = "", password: str = "", envoi: str = ""):
    """Liste commune des profils (compte principal seulement).
    L'appli envoie la sienne (paramètre « envoi » en JSON, ou corps d'un POST) : on fusionne et on renvoie le tout."""
    if not _is_admin(username, password):
        return JSONResponse({"error": "Accès refusé"}, status_code=401)
    if config.MODE == "miroir" or (request.method == "GET" and not envoi):
        return profiles.state()  # le miroir ne modifie rien
    try:
        body = json.loads(envoi) if envoi else await request.json()
    except Exception:
        return JSONResponse({"error": "JSON attendu"}, status_code=400)
    return await asyncio.to_thread(profiles.merge, body if isinstance(body, dict) else {})


# ---------------------------------------------------------------- signalements des applis

@app.api_route("/signaler", methods=["GET", "POST"])
async def signal(request: Request):
    """Une appli signale qu'une vidéo ne se lance pas (etat=echec) ou qu'elle marche (etat=ok)."""
    p = dict(request.query_params)
    if request.method == "POST":
        p.update(dict(await request.form()))
    if not _profile(p.get("username"), p.get("password")):
        return JSONResponse({"error": "Accès refusé"}, status_code=401)
    kind = {"movie": "vod", "live": "live", "vod": "vod", "series": "series"}.get(str(p.get("type")), "")
    res = await asyncio.to_thread(reports.report, kind, str(p.get("id", "")), p.get("etat") == "ok")
    return {"resultat": res}


# ---------------------------------------------------------------- admin (JSON)

def _deny():
    return PlainTextResponse("Accès refusé", status_code=401)


@app.get("/admin/status")
async def status(username: str = "", password: str = ""):
    if not _is_admin(username, password):
        return _deny()
    last = db.get_meta("last_sync")
    return {
        "version": config.VERSION,
        "mode": config.MODE,
        "derniere_synchro": dt.datetime.fromtimestamp(int(last)).isoformat() if last else None,
        "stats": json.loads(db.get_meta("last_stats", "{}") or "{}"),
        "tests": checker.stats(),
        "fournisseur": dict(zip(("niveau", "titre", "detail"), health.status())),
        "tmdb": tmdb.stats() if tmdb.enabled() else "clé absente",
        "radios": len(refdata.radios()),
        "guide_tv": epg.available(),
        "profils": [p["identifiant"] for p in settings.profiles()],
    }


@app.get("/admin/sync")
async def force_sync(username: str = "", password: str = ""):
    if not _is_admin(username, password):
        return _deny()
    return await asyncio.to_thread(sync.run)


@app.get("/admin/check")
async def force_check(username: str = "", password: str = "", limit: int = 20):
    """Teste immédiatement `limit` flux (hors plage horaire)."""
    if not _is_admin(username, password):
        return _deny()
    return await asyncio.to_thread(checker.run, limit)


@app.get("/admin/tmdb")
async def force_tmdb(username: str = "", password: str = "", limit: int = 50):
    """Enrichit immédiatement `limit` films/séries via TMDB."""
    if not _is_admin(username, password):
        return _deny()
    return await asyncio.to_thread(tmdb.run, limit)


@app.get("/admin/epg")
async def force_epg(username: str = "", password: str = ""):
    if not _is_admin(username, password):
        return _deny()
    return await asyncio.to_thread(epg.build)


@app.get("/admin/export")
async def export(username: str = "", password: str = ""):
    """Archive utilisée par le miroir de secours (VPS)."""
    if not _is_admin(username, password):
        return _deny()
    path = await asyncio.to_thread(mirror.export)
    return FileResponse(path, media_type="application/gzip", filename="moteur-export.tar.gz",
                        background=BackgroundTask(shutil.rmtree, os.path.dirname(path), True))
